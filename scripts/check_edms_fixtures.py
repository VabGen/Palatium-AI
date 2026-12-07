#!/usr/bin/env python
"""Gate: EDMS fixtures have no secrets; meta is synthetic XOR recorded+sanitized."""

from __future__ import annotations

import json
import re
import subprocess
import sys

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES = _ROOT / "tests" / "fixtures" / "edms"
_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER_RE = re.compile(r"Bearer\s+\S{8,}", re.IGNORECASE)


def _fail(msg: str) -> None:
    print(f"EDMS fixture gate FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def _git_indexed_paths() -> list[str]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=_ROOT,
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        # Not a git checkout — skip index check.
        return []
    raw = completed.stdout.split(b"\0")
    return [p.decode("utf-8", errors="replace") for p in raw if p]


def check_index() -> None:
    for path in _git_indexed_paths():
        posix = path.replace("\\", "/")
        if "/tests/fixtures/edms/_raw/" in f"/{posix}":
            _fail(f"forbidden path is tracked: {posix}")
        if posix.endswith("_denylist.txt"):
            _fail(f"forbidden path is tracked: {posix}")
        if "/edms_capture_" in f"/{posix}" or posix.startswith("edms_capture_"):
            _fail(f"forbidden path is tracked: {posix}")


def check_fixture_file(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if _JWT_RE.search(text) or _BEARER_RE.search(text):
        _fail(f"secret-like string in {path.relative_to(_ROOT).as_posix()}")
    data = json.loads(text)
    if not isinstance(data, dict):
        _fail(f"{path.name}: root must be object")
    synthetic = data.get("_synthetic") is True
    recorded = data.get("_source") == "recorded" and data.get("_sanitized") is True
    if synthetic and recorded:
        _fail(f"{path.name}: both _synthetic and recorded+sanitized")
    if not synthetic and not recorded:
        _fail(f"{path.name}: need _synthetic:true OR (_source:recorded + _sanitized:true)")


def main() -> int:
    if not _FIXTURES.is_dir():
        _fail(f"missing {_FIXTURES}")
    check_index()
    files = sorted(_FIXTURES.rglob("*.json"))
    # Ignore anything under _raw even if present locally.
    files = [p for p in files if "_raw" not in p.parts]
    if not files:
        _fail("no fixture JSON files found")
    for path in files:
        check_fixture_file(path)
    print(f"EDMS fixture gate OK ({len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
