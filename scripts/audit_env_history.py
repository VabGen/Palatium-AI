#!/usr/bin/env python
"""Report historical non-empty secrets in tracked env files (I1.2).

Read-only: ``git log -p`` over tracked env paths. Prints commit + file + key only.
Never prints values. Does not rewrite history.
"""

from __future__ import annotations

import re
import subprocess
import sys

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from check_env_secrets import (  # noqa: E402
    _JWT_RE,
    is_dsn_like_key,
    is_secret_key_name,
    list_tracked_env_files,
    strip_value,
    value_has_userinfo_url,
    value_looks_like_secret_material,
)

_PLUS_ASSIGN_RE = re.compile(
    r"^\+(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$",
)
_COMMIT_RE = re.compile(r"^commit ([0-9a-f]{7,40})\b")
_DIFF_GIT_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")


def _interesting_addition(key: str, value: str) -> bool:
    if not value:
        return False
    if value_looks_like_secret_material(value):
        return True
    if is_dsn_like_key(key) and value_has_userinfo_url(value):
        return True
    if is_secret_key_name(key):
        return True
    return bool(_JWT_RE.search(value))


def audit_history(*, root: Path = _ROOT) -> list[str]:
    files = list_tracked_env_files(root)
    if not files:
        return []
    rels = [p.relative_to(root).as_posix() for p in files]
    # No --follow: it requires a single path; we audit the current tracked set.
    completed = subprocess.run(  # noqa: S603
        ["git", "log", "-p", "--", *rels],  # noqa: S607
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        print("audit_env_history: git log failed", file=sys.stderr)
        raise SystemExit(1)

    lines_out: list[str] = []
    commit = "?"
    current_file = "?"
    seen: set[tuple[str, str, str]] = set()

    for line in completed.stdout.splitlines():
        commit_match = _COMMIT_RE.match(line)
        if commit_match:
            commit = commit_match.group(1)
            continue
        diff_match = _DIFF_GIT_RE.match(line)
        if diff_match:
            current_file = diff_match.group(2)
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        assign = _PLUS_ASSIGN_RE.match(line)
        if assign is None:
            # JWT-like raw addition without KEY=
            body = line[1:]
            if _JWT_RE.search(body) or value_has_userinfo_url(body):
                key = "(raw-line)"
                item = (commit, current_file, key)
                if item not in seen:
                    seen.add(item)
                    lines_out.append(f"{commit}\t{current_file}\t{key}")
            continue
        key, raw_val = assign.group(1), assign.group(2)
        value = strip_value(raw_val)
        if not _interesting_addition(key, value):
            continue
        item = (commit, current_file, key)
        if item in seen:
            continue
        seen.add(item)
        lines_out.append(f"{commit}\t{current_file}\t{key}")
    return lines_out


def main() -> int:
    rows = audit_history()
    if not rows:
        print("audit_env_history: no secret-shaped additions found")
        return 0
    print("commit\tfile\tkey")
    for row in rows:
        print(row)
    print(f"audit_env_history: {len(rows)} hit(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
