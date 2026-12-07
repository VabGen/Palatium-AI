#!/usr/bin/env python3
"""Vendored skill helpers: provenance + compilability gate (they skip the style lint).

Why this exists
---------------
``skills/procedural/<skill>/scripts/`` holds third-party helper code copied from Kimi packs by
``scripts/import_kimi_skills.py --copy-scripts``. The agent may run it, but it is not ours to
restyle. Measured on 2026-12-05 over the 39 vendored files: 462 of 1 163 ``ruff check .``
findings are Chinese/fullwidth punctuation inside user-facing messages, 406 are CLI ``print``
calls that *are* the program's stdout contract, and the rest are upstream docstring and
complexity style. Rewriting them would translate a third party's output and change behaviour
with no test coverage — a worse trade than scoping the linter.

So ``pyproject.toml`` excludes those two directories from the style gate, and this script is
the replacement gate:

1. **Vendor only.** A skill folder that ships ``scripts/`` or ``bin/`` must be a recorded
   import in ``skills/procedural/.kimi-import.json``. A hand-authored helper that rode the
   exclusion fails here: put it in the repository ``scripts/`` (linted) instead, or get the
   owner's approval to vendor it.
2. **Still compiles.** Every ``.py`` is parsed and compiled; a truncated or corrupted copy
   fails instead of reaching the agent.
3. **Still text.** The importer copies source and small data files only; a binary blob in
   those folders is a finding, not an asset.

Syntax and undefined names are re-checked by ruff with only ``E9,F63,F82,F821`` selected in
``scripts/ci_quality.py``: style is skipped, "this file cannot even be imported" is not.
"""

from __future__ import annotations

import json
import sys

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SKILLS_ROOT = _REPO_ROOT / "skills" / "procedural"
_PROVENANCE_NAME = ".kimi-import.json"
#: Helper folders the importer may write under a skill. Both are excluded in ``pyproject.toml``.
_HELPER_DIRS = ("scripts", "bin")


def vendor_names(provenance: Path) -> frozenset[str]:
    """Skill names recorded as imports; an unreadable provenance means "nothing is vendor".

    Fail-closed on purpose: if the record is gone, every helper folder becomes a finding and
    the exclusion cannot quietly cover hand-written code.
    """
    try:
        payload = json.loads(provenance.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return frozenset()
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return frozenset(entries) if isinstance(entries, dict) else frozenset()


def skill_script_dirs(root: Path) -> tuple[Path, ...]:
    """Every ``<skill>/scripts`` or ``<skill>/bin`` folder, sorted for a stable report."""
    found = [entry for entry in root.glob("*/*") if entry.is_dir() and entry.name in _HELPER_DIRS]
    return tuple(sorted(found))


def collect_findings(root: Path = _SKILLS_ROOT, provenance: Path | None = None) -> list[str]:
    """Provenance, compile and text findings for the vendored helper folders."""
    record = provenance if provenance is not None else root / _PROVENANCE_NAME
    vendor = vendor_names(record)
    findings: list[str] = []
    for helper_dir in skill_script_dirs(root):
        skill = helper_dir.parent.name
        relative_dir = f"{skill}/{helper_dir.name}"
        if skill not in vendor:
            findings.append(
                f"{relative_dir}: not a recorded vendor import — a hand-authored helper belongs "
                "in the repository scripts/ folder (linted), not in the excluded skill folders"
            )
        for path in sorted(helper_dir.rglob("*")):
            if not path.is_file():
                continue
            relative = f"{relative_dir}/{path.relative_to(helper_dir).as_posix()}"
            data = path.read_bytes()
            if b"\x00" in data[:8192]:
                findings.append(f"{relative}: binary file — the importer carries text only")
                continue
            if path.suffix != ".py":
                continue
            try:
                compile(data.decode("utf-8"), str(path), "exec")
            except UnicodeDecodeError:
                findings.append(f"{relative}: not UTF-8 text")
            except SyntaxError as exc:
                findings.append(f"{relative}:{exc.lineno or 0}: does not compile ({exc.msg})")
    return findings


def main() -> int:
    """Print the verdict; exit 1 on any finding."""
    findings = collect_findings()
    if findings:
        print(f"skill scripts gate FAIL ({len(findings)} finding(s)):")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    helpers = skill_script_dirs(_SKILLS_ROOT)
    files = sum(1 for helper in helpers for path in helper.rglob("*") if path.is_file())
    print(f"skill scripts: OK ({len(helpers)} vendor helper folder(s), {files} file(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
