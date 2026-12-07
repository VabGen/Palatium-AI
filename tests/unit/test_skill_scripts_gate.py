# tests/unit/test_skill_scripts_gate.py

"""The vendored-scripts gate must be able to *fail* (ADR-0038).

``skills/procedural/<skill>/scripts/`` holds third-party helper code from Kimi packs. It is
excluded from ``ruff check`` because 462 of its 1 163 findings are fullwidth punctuation in the
tools' own Chinese messages and 406 are CLI prints that are their stdout contract. The
exclusion is only defensible while a replacement gate holds, so this module pins the three
properties that gate claims:

* the folder is a **recorded** import (hand-authored code cannot ride the exclusion),
* every ``.py`` **compiles** (a truncated copy is caught here, not by the agent at runtime),
* the file is **text** (the importer carries source and small data only).

The ``pyproject`` test is the other half: an exclusion nobody asserts is folklore, and removing
it would quietly put 1 163 style findings back on the whole-repo gate.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tomllib

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SKILLS_ROOT = _REPO_ROOT / "skills" / "procedural"
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "check_skill_scripts.py"


def _load_module() -> ModuleType:
    """Import ``scripts/check_skill_scripts.py`` without making ``scripts`` a package."""
    spec = importlib.util.spec_from_file_location("check_skill_scripts_under_test", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_skill_scripts_under_test"] = module
    spec.loader.exec_module(module)
    return module


def _vendor_tree(tmp_path: Path, *, name: str = "imported-pack", recorded: bool = True) -> tuple[Path, Path]:
    """A skills root with one helper folder and a provenance record it may or may not be in."""
    root = tmp_path / "procedural"
    helper = root / name / "scripts"
    helper.mkdir(parents=True)
    (helper / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    entries = {"entries": {name: {"origin": "zip:x.zip"}}} if recorded else {"entries": {}}
    provenance = root / ".kimi-import.json"
    provenance.write_text(json.dumps(entries), encoding="utf-8")
    return root, provenance


def test_repository_passes_its_own_gate() -> None:
    module = _load_module()

    assert module.collect_findings() == []


def test_a_hand_authored_helper_cannot_ride_the_exclusion(tmp_path: Path) -> None:
    module = _load_module()
    root, provenance = _vendor_tree(tmp_path, recorded=False)

    findings = module.collect_findings(root, provenance)

    assert len(findings) == 1
    assert findings[0].startswith("imported-pack/scripts:")
    assert "not a recorded vendor import" in findings[0]


def test_a_truncated_script_is_reported(tmp_path: Path) -> None:
    module = _load_module()
    root, provenance = _vendor_tree(tmp_path)
    (root / "imported-pack" / "scripts" / "helper.py").write_text("def broken(:\n", encoding="utf-8")

    findings = module.collect_findings(root, provenance)

    assert len(findings) == 1
    assert "does not compile" in findings[0]


def test_a_binary_blob_is_reported(tmp_path: Path) -> None:
    module = _load_module()
    root, provenance = _vendor_tree(tmp_path)
    (root / "imported-pack" / "scripts" / "blob.bin").write_bytes(b"\x00\x01\x02")

    findings = module.collect_findings(root, provenance)

    assert len(findings) == 1
    assert "binary file" in findings[0]


def test_a_missing_provenance_record_fails_closed(tmp_path: Path) -> None:
    """Losing ``.kimi-import.json`` must not turn every helper folder into "vendor"."""
    module = _load_module()
    root, _ = _vendor_tree(tmp_path)
    (root / ".kimi-import.json").unlink()

    findings = module.collect_findings(root, root / ".kimi-import.json")

    assert len(findings) == 1
    assert "not a recorded vendor import" in findings[0]


def test_pyproject_excludes_exactly_the_vendor_helper_folders() -> None:
    """The style exclusion is asserted here so it cannot be dropped without a red test."""
    config = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    exclude = set(config["tool"]["ruff"]["exclude"])

    assert {"skills/procedural/*/scripts/**", "skills/procedural/*/bin/**"} <= exclude
    helpers = _load_module().skill_script_dirs(_SKILLS_ROOT)
    assert helpers, "no vendored helper folder found — the exclusion would be untested"
    for helper in helpers:
        assert helper.name in {"scripts", "bin"}
        assert helper.relative_to(_REPO_ROOT).as_posix().startswith("skills/procedural/")


def test_main_exit_code_matches_findings(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "collect_findings", list)
    assert module.main() == 0
    assert "skill scripts: OK" in capsys.readouterr().out

    monkeypatch.setattr(module, "collect_findings", lambda: ["pack/scripts/x.py: does not compile"])
    assert module.main() == 1
    assert "skill scripts gate FAIL" in capsys.readouterr().out
