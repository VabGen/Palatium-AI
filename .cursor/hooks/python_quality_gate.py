#!/usr/bin/env python
"""afterFileEdit — run ruff (and mypy --strict) on the file the agent just wrote.

An edit event is fire-and-forget: the write already happened, so this hook cannot deny and
must not pretend to. It reports into the Hooks output channel and
``.cursor/logs/quality-gate.log`` — the place a human looks when a wave "passed" locally but
died in CI.

Deliberately narrow:

* only ``.py`` files — YAML/TS linting has its own gates (082/084);
* generated trees (``__pycache__``, caches, migrations) are skipped: they are not hand-written;
* a missing tool logs a warning instead of failing the hook — "tool not installed" is not a
  quality finding, and a red hook for a missing binary trains people to ignore hooks.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time

from pathlib import Path

_LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
_LOG_FILE = _LOG_DIR / "quality-gate.log"
_SKIP_MARKERS: tuple[str, ...] = ("__pycache__", ".mypy_cache", ".ruff_cache", "/migrations/")
_TIMEOUT_SEC = 55


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # a non-permission hook must never break the edit flow
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _append_log(lines: list[str]) -> None:
    """Append the run report to the quality-gate log, never raising into the hook."""
    with contextlib.suppress(OSError):
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}]\n")
            handle.writelines(f"  {line}\n" for line in lines)


def _run(argv: list[str]) -> tuple[bool, str]:
    """Run one tool; return ``(ok, output)``. A missing tool is ``ok`` with a warning."""
    try:
        completed = subprocess.run(  # noqa: S603  # argv is built here, never from stdin
            argv,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SEC,
            check=False,
        )
    except FileNotFoundError:
        return True, f"WARNING {' '.join(argv[:3])}: tool not found in PATH — skipped"
    except subprocess.TimeoutExpired:
        return False, f"TIMEOUT {' '.join(argv[:3])} > {_TIMEOUT_SEC}s"
    output = (completed.stdout + completed.stderr).strip()
    return completed.returncode == 0, output


def main() -> None:
    """Lint and type-check the edited Python file, if it is one."""
    payload = _read_stdin_json()
    if payload is None:
        print("{}")
        return

    file_path = str(payload.get("file_path") or "")
    normalized = file_path.replace("\\", "/")
    if not normalized.endswith(".py") or any(marker in normalized for marker in _SKIP_MARKERS):
        print("{}")
        return

    lines: list[str] = []
    failed = False
    for argv in (
        ["uv", "run", "ruff", "check", "--fix", file_path],
        ["uv", "run", "mypy", "--strict", file_path],
    ):
        ok, output = _run(argv)
        if not ok:
            failed = True
        lines.append(f"{'OK' if ok else 'FAIL'} {' '.join(argv[3:5])}")
        if output:
            lines.append(output)

    _append_log(lines)
    if failed:
        sys.stderr.write("\n".join(lines) + "\n")
    print("{}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # afterFileEdit output must stay valid JSON
        sys.stderr.write(f"quality-gate hook failed: {type(exc).__name__}\n")
        print("{}")
