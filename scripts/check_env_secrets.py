#!/usr/bin/env python
"""Gate: tracked env files must not embed live secrets (I1.2 / I1.3).

Scans ``git ls-files`` under ``env/`` and root ``.env*``. ``*.example`` files may
hold empty values or placeholders only for secret-named keys. Failures name
file + key + rule only — never the value.

Baseline mode (I1.3)
--------------------
``--baseline PATH`` loads a grandfather list of ``{file, key, rule}`` (no values).
The gate fails only on findings **not** in that list.

Limitation: a key already present in the baseline can change to a *new* secret
value without failing — we do not store value digests. Goal is an empty baseline
after secrets leave tracked files.

``--write-baseline PATH`` records the current finding set (creates/overwrites).
``--prune`` rewrites the baseline to ``baseline ∩ current`` (list only shrinks;
never adds new keys).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_BASELINE = _ROOT / "scripts" / "check_env_secrets.baseline.json"

# --- secret-name rules (constants at top; reuse Settings SecretStr aliases) ---

_SETTINGS_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ATTACHMENTS_MINIO_ACCESS_KEY",
        "ATTACHMENTS_MINIO_SECRET_KEY",
        "COHERE_EMBEDDING_API_KEY",
        "EDMS_USER_BEARER",
        "GRAPHITI_NEO4J_PASSWORD",
        "HITL_NOTIFY_SLACK_BOT_TOKEN",
        "HITL_NOTIFY_SMTP_PASSWORD",
        "HITL_SIGNING_SECRET",
        "JWT_SECRET",
        "LANGCHAIN_API_KEY",
        "MCP_AUTH_TOKEN",
        "MCP_CONSUL_TOKEN",
        "MCP_JWT_SECRET",
        "MCP_SERVER_AUTH_TOKENS",
        "MEM0_API_KEY",
        "OLLAMA_API_KEY",
        "OLLAMA_EMBEDDING_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_EMBEDDING_API_KEY",
        "PALATIUM_GATEWAY_KEY",
        "POSTGRES_PASSWORD",
        "QWEN_API_KEY",
        "QWEN_EMBEDDING_API_KEY",
        "REDIS_PASSWORD",
        "WEB_FALLBACK_API_KEY",
    }
)

_SECRET_SUFFIXES: tuple[str, ...] = (
    "_SECRET",
    "_PASSWORD",
    "_PASS",
    "_TOKEN",
    "_KEY",
)
_SECRET_PREFIXES: tuple[str, ...] = ("JWT_", "REFRESH")

_KEY_NAME_EXCEPTIONS: frozenset[str] = frozenset(
    {
        "JWT_ALGORITHM",
        "JWT_AUDIENCE",
        "JWT_DEV_TOKEN_TTL_SECONDS",
        "JWT_ISSUER",
        "JWKS_URL",
    }
)

_DSN_LIKE_SUFFIXES: tuple[str, ...] = ("_DSN",)

_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER_RE = re.compile(r"Bearer\s+\S{8,}", re.IGNORECASE)
_ASSIGN_RE = re.compile(
    r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$",
)
_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:<[^>]+>|changeme|change.?me|example|replace.?me|todo|xxx|your-.+)$",
)

RULE_JWT_LIKE = "jwt_like"
RULE_BEARER_LIKE = "bearer_like"
RULE_URL_USERINFO = "url_userinfo"
RULE_DSN_CREDENTIALS = "dsn_credentials"
RULE_SECRET_KEY_NONEMPTY = "secret_key_nonempty"  # noqa: S105  # rule id, not a secret
RULE_SECRET_KEY_EXAMPLE = "secret_key_example"  # noqa: S105  # rule id, not a secret


@dataclass(frozen=True, order=True)
class Finding:
    """One gate hit: path + key + rule. Never carries a secret value."""

    file: str
    key: str
    rule: str

    def message(self) -> str:
        return f"{self.file}: rule={self.rule} key={self.key}"

    def baseline_id(self) -> tuple[str, str, str]:
        return (self.file, self.key, self.rule)


def is_secret_key_name(key: str) -> bool:
    """True when the env key name must stay empty (except DSN-like)."""
    upper = key.upper()
    if upper in _KEY_NAME_EXCEPTIONS:
        return False
    if upper in _SETTINGS_SECRET_KEYS:
        return True
    if any(upper.endswith(suffix) for suffix in _SECRET_SUFFIXES):
        return True
    return any(upper.startswith(prefix) for prefix in _SECRET_PREFIXES)


def is_dsn_like_key(key: str) -> bool:
    return key.upper().endswith(_DSN_LIKE_SUFFIXES)


def strip_value(raw: str) -> str:
    """Strip whitespace and matching quotes; keep content otherwise."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1].strip()
    if " #" in text and not text.startswith(("'", '"')):
        text = text.split(" #", 1)[0].rstrip()
    return text


def is_placeholder_value(value: str) -> bool:
    if not value:
        return True
    if "<" in value and ">" in value:
        return True
    if _PLACEHOLDER_RE.fullmatch(value):
        return True
    lowered = value.casefold()
    return lowered in {"changeme", "example", "replace-me", "your-secret-here"}


def value_has_userinfo_url(value: str) -> bool:
    """True when any URL-shaped substring embeds user:pass@host."""
    for match in re.finditer(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s\"']+", value):
        parsed = urlparse(match.group(0))
        if parsed.username is not None or parsed.password is not None:
            return True
    return False


def value_looks_like_secret_material(value: str) -> bool:
    if not value:
        return False
    if _JWT_RE.search(value):
        return True
    if _BEARER_RE.search(value):
        return True
    return value_has_userinfo_url(value)


def parse_env_assignments(text: str) -> list[tuple[str, str]]:
    """Return (key, stripped_value) pairs; ignore comments and blank lines."""
    out: list[tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        matched = _ASSIGN_RE.match(line)
        if matched is None:
            continue
        key, raw_val = matched.group(1), matched.group(2)
        out.append((key, strip_value(raw_val)))
    return out


def classify_assignment(*, path: str, key: str, value: str, example_file: bool) -> Finding | None:
    """Return a Finding (no value) or None when the assignment is allowed."""
    if value_looks_like_secret_material(value):
        if _JWT_RE.search(value):
            return Finding(path, key, RULE_JWT_LIKE)
        if _BEARER_RE.search(value):
            return Finding(path, key, RULE_BEARER_LIKE)
        if value_has_userinfo_url(value):
            return Finding(path, key, RULE_URL_USERINFO)
        return Finding(path, key, RULE_URL_USERINFO)

    if is_dsn_like_key(key):
        if value_has_userinfo_url(value):
            return Finding(path, key, RULE_DSN_CREDENTIALS)
        return None

    if not is_secret_key_name(key):
        return None

    if example_file:
        if is_placeholder_value(value):
            return None
        return Finding(path, key, RULE_SECRET_KEY_EXAMPLE)
    if value:
        return Finding(path, key, RULE_SECRET_KEY_NONEMPTY)
    return None


def check_assignment(*, path: str, key: str, value: str, example_file: bool) -> str | None:
    """Return failure message (no value) or None when OK."""
    hit = classify_assignment(path=path, key=key, value=value, example_file=example_file)
    return None if hit is None else hit.message()


def list_tracked_env_files(root: Path = _ROOT) -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "-z", "--", "env", ".env", ".env.*"],  # noqa: S607
        cwd=root,
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        return []
    paths: list[Path] = []
    for raw in completed.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="replace").replace("\\", "/")
        name = Path(rel).name
        if not (name.startswith(".env") or rel.startswith("env/")):
            continue
        if name.endswith(".local"):
            continue
        paths.append(root / rel)
    return sorted({p.resolve() for p in paths if p.is_file()})


def collect_findings(path: Path, *, root: Path = _ROOT) -> list[Finding]:
    rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
    example_file = path.name.endswith(".example") or ".example." in path.name
    text = path.read_text(encoding="utf-8")
    hits: list[Finding] = []
    for key, value in parse_env_assignments(text):
        hit = classify_assignment(path=rel, key=key, value=value, example_file=example_file)
        if hit is not None:
            hits.append(hit)
    return hits


def check_env_file(path: Path, *, root: Path = _ROOT) -> list[str]:
    return [hit.message() for hit in collect_findings(path, root=root)]


def scan_repo(root: Path = _ROOT) -> list[Finding]:
    files = list_tracked_env_files(root)
    hits: list[Finding] = []
    for path in files:
        hits.extend(collect_findings(path, root=root))
    return sorted(set(hits))


def load_baseline(path: Path) -> set[tuple[str, str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "findings" not in raw:
        raise ValueError(f"invalid baseline shape: {path}")
    items = raw["findings"]
    if not isinstance(items, list):
        raise ValueError(f"baseline findings must be a list: {path}")
    out: set[tuple[str, str, str]] = set()
    for row in items:
        if not isinstance(row, dict):
            raise ValueError("baseline finding must be an object")
        file_ = row.get("file")
        key = row.get("key")
        rule = row.get("rule")
        if not isinstance(file_, str) or not isinstance(key, str) or not isinstance(rule, str):
            raise ValueError("baseline finding needs string file/key/rule")
        if "value" in row or "hash" in row or "digest" in row:
            raise ValueError("baseline must not store value/hash/digest fields")
        out.add((file_, key, rule))
    return out


def write_baseline(path: Path, findings: list[Finding]) -> None:
    payload = {
        "version": 1,
        "note": (
            "Grandfathered env-secret findings (file+key+rule only). "
            "No values/hashes. Temporary — goal is an empty findings list."
        ),
        "findings": [asdict(item) for item in sorted(set(findings))],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        nargs="?",
        const=str(_DEFAULT_BASELINE),
        default=None,
        help="Fail only on findings not listed in this baseline JSON (default path if flag alone)",
    )
    parser.add_argument(
        "--write-baseline",
        nargs="?",
        const=str(_DEFAULT_BASELINE),
        default=None,
        help="Write current findings to baseline JSON and exit 0",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Rewrite baseline to baseline ∩ current (shrink only); requires --baseline",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    findings = scan_repo(_ROOT)

    if args.write_baseline is not None:
        out = Path(args.write_baseline)
        write_baseline(out, findings)
        print(f"env secrets baseline written: {out.as_posix()} ({len(set(findings))} findings)")
        return 0

    if args.baseline is None:
        if args.prune:
            print("env secrets gate FAIL: --prune requires --baseline", file=sys.stderr)
            return 1
        if not findings:
            print("env secrets gate OK (no findings)")
            return 0
        for hit in findings:
            print(f"env secrets gate FAIL: {hit.message()}", file=sys.stderr)
        return 1

    baseline_path = Path(args.baseline)
    if not baseline_path.is_file():
        print(f"env secrets gate FAIL: baseline missing: {baseline_path}", file=sys.stderr)
        return 1
    baseline = load_baseline(baseline_path)
    current_ids = {hit.baseline_id() for hit in findings}
    novel = sorted(hit for hit in findings if hit.baseline_id() not in baseline)

    if args.prune:
        kept = [hit for hit in findings if hit.baseline_id() in baseline]
        # Shrink-only: never add novel keys via prune.
        write_baseline(baseline_path, kept)
        print(f"env secrets baseline pruned: {len(baseline)} -> {len(kept)} (file={baseline_path.as_posix()})")

    if novel:
        for hit in novel:
            print(f"env secrets gate FAIL: new finding {hit.message()}", file=sys.stderr)
        return 1

    stale = len(baseline - current_ids)
    print(
        f"env secrets gate OK (baseline; current={len(current_ids)} "
        f"grandfathered; stale_in_baseline={stale}; use --prune to drop stale)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
