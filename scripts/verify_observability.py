#!/usr/bin/env python
"""Verify that the observability profile can actually store traces (SPEC-006 §7).

Why this exists: the stack reported healthy, yet traces were never written —
``langfuse-web`` crash-looped with *"CLICKHOUSE_PASSWORD … not URL-encoded"* and
*"dial tcp: lookup clickhouse: i/o timeout"* while ClickHouse itself passed its healthcheck.
A green healthcheck is not a green pipeline, so this script checks the *contract* between
compose, the env file and the running containers, and names the failing link.

Two modes:

* ``--static-only`` — no containers: env file completeness, secret shape, and the compose
  contract (credentials in ``CLICKHOUSE_*_URL``, explicit ClickHouse hostname). Runs on a
  laptop before the first ``up``, and in CI where the profile is not started.
* default — the above plus live checks inside the containers: DNS, HTTP auth through the
  URL the app itself uses, migration tables, restart count, Langfuse health.

Exit codes: ``0`` all checks pass, ``1`` at least one failure, ``2`` live checks could not
run (docker or the profile is absent). Never prints secret values.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib import error, request

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ENV = _ROOT / "env" / ".env"
_COMPOSE = _ROOT / "docker-compose.yml"
_PROFILE = "observability"
_NO_RESTART_WINDOW_SECONDS = 300

#: Langfuse substitutes the credential into ``CLICKHOUSE_*_URL`` verbatim, so it must survive
#: URL parsing without percent-encoding. Same rule the Redis connection string already states.
_URL_SAFE_SECRET = re.compile(r"^[A-Za-z0-9_-]{12,}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

#: Keys the profile cannot start without (mirrors the ``:?`` guards in docker-compose.yml).
_REQUIRED_KEYS = (
    "CLICKHOUSE_PASSWORD",
    "LANGFUSE_ENCRYPTION_KEY",
    "LANGFUSE_NEXTAUTH_SECRET",
    "LANGFUSE_SALT",
    "LANGFUSE_INIT_USER_PASSWORD",
)
_MIN_SECRET_LEN = 32


@dataclass(frozen=True)
class Issue:
    """One check result. ``name`` is stable, ``detail`` is human-readable and secret-free."""

    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)

    def failures(self) -> list[Issue]:
        return [issue for issue in self.issues if not issue.ok]

    def render(self) -> str:
        lines = [f"[{'PASS' if issue.ok else 'FAIL'}] {issue.name:<34} {issue.detail}".rstrip() for issue in self.issues]
        lines.extend(f"[SKIP] {item}" for item in self.skipped)
        failed = len(self.failures())
        lines.append("")
        lines.append(f"verify_observability: {len(self.issues) - failed} passed, {failed} failed, {len(self.skipped)} skipped")
        return "\n".join(lines)


def _mask(value: str) -> str:
    """Hide a secret but keep enough shape to spot an obviously wrong value."""
    if len(value) <= 4:
        return "*" * len(value)
    return f"{value[:2]}…{value[-2:]}"


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file the way compose does: ``KEY=VALUE``, ``export`` optional, quotes kept off.

    Deliberately minimal — this is a pre-flight check, not a dotenv implementation. Interpolation
    (``${OTHER}``) is *not* resolved: a value that still contains ``${`` is reported as unusable,
    because that is what compose would hand the container if the referenced key is missing.
    """
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        elif " #" in value:
            # Unquoted values may carry a trailing comment (``KEY=1  # note``).
            value = value.split(" #", 1)[0].strip()
        values[key] = value
    return values


def check_env(values: dict[str, str]) -> list[Issue]:
    """Shape checks that fail *before* a container is created."""
    issues: list[Issue] = []
    for key in _REQUIRED_KEYS:
        present = bool(values.get(key, "").strip())
        issues.append(
            Issue(
                name=f"env: {key}",
                ok=present,
                detail="set" if present else "missing or empty — the profile refuses to start (`:?` in compose)",
            )
        )

    clickhouse_secret = values.get("CLICKHOUSE_PASSWORD", "")
    url_safe = bool(_URL_SAFE_SECRET.match(clickhouse_secret))
    issues.append(
        Issue(
            name="env: CLICKHOUSE_PASSWORD url-safe",
            ok=url_safe,
            detail=(
                f"{_mask(clickhouse_secret)} (12+ chars from A-Za-z0-9_-)"
                if url_safe
                else f"{_mask(clickhouse_secret) or 'empty'} — needs 12+ chars from A-Za-z0-9_-: it is "
                "substituted into CLICKHOUSE_URL and Langfuse rejects an unencoded credential"
            ),
        )
    )

    encryption_key = values.get("LANGFUSE_ENCRYPTION_KEY", "")
    key_ok = bool(_HEX64.match(encryption_key))
    issues.append(
        Issue(
            name="env: LANGFUSE_ENCRYPTION_KEY hex64",
            ok=key_ok,
            detail="64 lowercase hex chars"
            if key_ok
            else f"{_mask(encryption_key) or 'empty'} — upstream requires exactly 64 hex chars",
        )
    )

    for key in ("LANGFUSE_NEXTAUTH_SECRET", "LANGFUSE_SALT"):
        value = values.get(key, "")
        long_enough = len(value) >= _MIN_SECRET_LEN
        issues.append(
            Issue(
                name=f"env: {key} length",
                ok=long_enough,
                detail=f"{len(value)} chars" if long_enough else f"{len(value)} chars — needs >= {_MIN_SECRET_LEN}",
            )
        )

    unresolved = [key for key in _REQUIRED_KEYS if "${" in values.get(key, "")]
    issues.append(
        Issue(
            name="env: no unresolved ${VAR}",
            ok=not unresolved,
            detail="all required values literal" if not unresolved else f"compose would interpolate: {', '.join(unresolved)}",
        )
    )
    return issues


def check_compose_contract(text: str) -> list[Issue]:
    """Static contract on ``docker-compose.yml`` — the regressions SPEC-006 §1 describes.

    Text-level, not YAML-parsed: the point is to catch the exact shape (credentials inside
    both ClickHouse URLs, an explicit hostname) and to stay readable when it fails.
    """
    issues: list[Issue] = []
    http_url = re.search(r'^\s*CLICKHOUSE_URL:\s*"([^"]+)"', text, flags=re.MULTILINE)
    tcp_url = re.search(r'^\s*CLICKHOUSE_MIGRATION_URL:\s*"([^"]+)"', text, flags=re.MULTILINE)
    hostname = re.search(r"^\s*hostname:\s*clickhouse\s*$", text, flags=re.MULTILINE)

    for label, match, needle in (
        ("compose: CLICKHOUSE_URL creds", http_url, "@clickhouse:8123"),
        ("compose: CLICKHOUSE_MIGRATION_URL creds", tcp_url, "@clickhouse:9000"),
    ):
        value = match.group(1) if match else ""
        ok = bool(match) and "langfuse:${CLICKHOUSE_PASSWORD" in value and value.endswith(needle)
        issues.append(
            Issue(
                name=label,
                ok=ok,
                detail=value.replace("${CLICKHOUSE_PASSWORD:?set CLICKHOUSE_PASSWORD in env/.env}", "<secret>")
                if match
                else "key not found",
            )
        )

    issues.append(
        Issue(
            name="compose: clickhouse hostname",
            ok=bool(hostname),
            detail="hostname: clickhouse" if hostname else "missing — Langfuse resolves `clickhouse` by DNS",
        )
    )
    return issues


def _docker(argv: list[str], *, timeout: int) -> tuple[int, str]:
    """Run a docker command, returning ``(returncode, combined output)``."""
    executable = shutil.which("docker")
    if executable is None:
        return 127, "docker executable not found"
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [executable, *argv],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return completed.returncode, (completed.stdout + completed.stderr).strip()


def _compose(env_path: Path, *args: str) -> list[str]:
    return ["compose", "--env-file", str(env_path), "--profile", _PROFILE, *args]


#: One HTTP request through the URL the app itself uses. ``CLICKHOUSE_URL`` inside
#: langfuse-web already carries the encoded credential, so a 200 here proves the URL parses
#: *and* the credential matches the server — the two failure modes from SPEC-006 §1 at once.
_CLICKHOUSE_HTTP_PROBE = (
    "const u=new URL(process.env.CLICKHOUSE_URL);"
    "const p=new URLSearchParams({user:u.username,password:u.password,query:process.env.PROBE_QUERY});"
    "require('http').get(u.origin+'/?'+p.toString(),r=>{let d='';r.on('data',c=>d+=c);"
    "r.on('end',()=>{console.log(r.statusCode+' '+d.trim());process.exit(r.statusCode===200?0:1)})})"
    ".on('error',e=>{console.log('ERR '+e.message);process.exit(1)});"
)


def _clickhouse_probe(env_path: Path, query: str, *, timeout: int) -> tuple[int, str]:
    return _docker(
        [
            *_compose(
                env_path,
                "exec",
                "-T",
                "-e",
                f"PROBE_QUERY={query}",
                "langfuse-web",
                "node",
                "-e",
                _CLICKHOUSE_HTTP_PROBE,
            ),
        ],
        timeout=timeout,
    )


def check_live(env_path: Path, values: dict[str, str], *, timeout: int) -> tuple[list[Issue], list[str]]:
    """Checks that need the running profile. Returns ``(issues, skipped)``."""
    issues: list[Issue] = []
    skipped: list[str] = []

    code, output = _docker(["compose", "version"], timeout=timeout)
    if code != 0:
        skipped.append(f"live: docker :: {output}")
        return issues, skipped

    code, output = _docker(_compose(env_path, "ps", "--services", "--filter", "status=running"), timeout=timeout)
    running = set(output.split())
    missing = {"clickhouse", "langfuse-web", "langfuse-worker"} - running
    if missing:
        skipped.append(f"live: profile :: not running: {', '.join(sorted(missing))} (`up-full --profile {_PROFILE}`)")
        return issues, skipped

    code, output = _docker(
        _compose(env_path, "exec", "-T", "clickhouse", "wget", "--spider", "-q", "http://127.0.0.1:8123/ping"),
        timeout=timeout,
    )
    issues.append(Issue("live: clickhouse /ping", code == 0, "Ok" if code == 0 else output[-200:]))

    code, output = _docker(
        _compose(
            env_path,
            "exec",
            "-T",
            "langfuse-web",
            "node",
            "-e",
            "require('dns').lookup('clickhouse',(e,a)=>{if(e){console.log('ERR '+e.code);process.exit(1)}console.log('OK '+a)})",
        ),
        timeout=timeout,
    )
    issues.append(Issue("live: DNS clickhouse from web", code == 0, output[-120:] or "no output"))

    code, output = _clickhouse_probe(env_path, "SELECT 1", timeout=timeout)
    # `output` is "200 1"; a wrong credential produces "516 …" and the server message.
    issues.append(Issue("live: auth via CLICKHOUSE_URL", code == 0 and output.startswith("200"), output[-160:]))

    code, output = _clickhouse_probe(env_path, "SELECT count() FROM system.tables WHERE database='langfuse'", timeout=timeout)
    tables = output.split()[-1] if code == 0 else "0"
    issues.append(
        Issue(
            "live: migrations applied",
            code == 0 and tables.isdigit() and int(tables) > 0,
            f"{tables} table(s) in database langfuse" if code == 0 else output[-160:],
        )
    )

    for service in ("langfuse-web", "langfuse-worker"):
        code, container = _docker(_compose(env_path, "ps", "-q", service), timeout=timeout)
        if code != 0 or not container:
            issues.append(Issue(f"live: {service} restarts", ok=False, detail="container not found"))
            continue
        code, output = _docker(["inspect", "--format", "{{.RestartCount}} {{.State.StartedAt}}", container], timeout=timeout)
        restarts, _, started = output.partition(" ")
        uptime = _seconds_since(started)
        ok = code == 0 and restarts.strip() == "0" and uptime is not None and uptime >= _NO_RESTART_WINDOW_SECONDS
        detail = (
            f"0 restarts, up {int(uptime)}s (>= {_NO_RESTART_WINDOW_SECONDS}s)"
            if ok and uptime is not None
            else f"restarts={restarts.strip() or '?'} uptime={None if uptime is None else int(uptime)}s"
        )
        issues.append(Issue(f"live: {service} restarts", ok=ok, detail=detail))

    issues.append(_langfuse_health(values.get("LANGFUSE_PUBLISH_PORT", "3000"), timeout=timeout))
    return issues, skipped


def _seconds_since(timestamp: str) -> float | None:
    """Seconds since an RFC3339 timestamp from ``docker inspect``; ``None`` if unparsable."""
    cleaned = timestamp.strip()
    if not cleaned:
        return None
    try:
        started = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return (datetime.now(UTC) - started).total_seconds()


def _langfuse_health(port: str, *, timeout: int) -> Issue:
    url = f"http://127.0.0.1:{port}/api/public/health"
    try:
        with request.urlopen(url, timeout=timeout) as response:
            status = response.status
            body = response.read(200).decode("utf-8", "replace").strip()
    except (error.URLError, OSError) as exc:
        return Issue("live: langfuse health", ok=False, detail=f"{url} unreachable ({type(exc).__name__})")
    return Issue("live: langfuse health", ok=status == 200, detail=f"{status} {body}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the observability profile (SPEC-006).")
    parser.add_argument("--env-file", type=Path, default=_DEFAULT_ENV, help="dotenv file (default: env/.env)")
    parser.add_argument("--static-only", action="store_true", help="skip checks that need running containers")
    parser.add_argument("--timeout", type=int, default=30, help="seconds per docker command")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable output")
    args = parser.parse_args(argv)

    report = Report()

    if not args.env_file.exists():
        report.add(Issue("env: file", ok=False, detail=f"{args.env_file} not found (copy env/.env.example)"))
        return _finish(report, as_json=args.as_json, code=1)

    values = parse_env_file(args.env_file)
    report.issues.extend(check_env(values))
    report.issues.extend(check_compose_contract(_COMPOSE.read_text(encoding="utf-8")))

    if args.static_only:
        report.skipped.append("live: all :: --static-only")
        return _finish(report, as_json=args.as_json, code=1 if report.failures() else 0)

    issues, skipped = check_live(args.env_file, values, timeout=args.timeout)
    report.issues.extend(issues)
    report.skipped.extend(skipped)

    if report.failures():
        return _finish(report, as_json=args.as_json, code=1)
    if skipped and not issues:
        return _finish(report, as_json=args.as_json, code=2)
    return _finish(report, as_json=args.as_json, code=0)


def _finish(report: Report, *, as_json: bool, code: int) -> int:
    if as_json:
        payload = {
            "ok": not report.failures(),
            "issues": [{"name": issue.name, "ok": issue.ok, "detail": issue.detail} for issue in report.issues],
            "skipped": report.skipped,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(report.render())
    return code


if __name__ == "__main__":
    sys.exit(main())
