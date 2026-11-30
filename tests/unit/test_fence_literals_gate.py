# tests/unit/test_fence_literals_gate.py

"""The fence-literal gate must be able to *fail* (S1, 050).

``scripts/check_fence_literals.py`` is the enforcement half of "one fence grammar":
after S1 the envelope delimiters live in ``core/prompting/fences.py`` only. A gate that
silently stopped recognising a builder would leave the next copy free to drift, and the
drift is invisible until a payload closes an envelope in one path and not another.

Literals here are assembled at runtime (``_OPEN``) — the gate scans ``src/`` only, but a
test that spelled the marker would teach the next reader the wrong convention.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "check_fence_literals.py"
_OPEN = "<" * 3


def _load_module() -> ModuleType:
    """Import ``scripts/check_fence_literals.py`` without making ``scripts`` a package."""
    spec = importlib.util.spec_from_file_location("check_fence_literals_under_test", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_fence_literals_under_test"] = module
    spec.loader.exec_module(module)
    return module


def _package(tmp_path: Path, *, name: str, source: str) -> tuple[ModuleType, Path]:
    module = _load_module()
    root = tmp_path / "palatium_ai" / name
    root.mkdir(parents=True)
    (root / "module.py").write_text(source, encoding="utf-8")
    module._SRC = tmp_path / "palatium_ai"
    return module, root


def test_repository_spells_the_grammar_in_one_place() -> None:
    """The artefact the gate protects: this repo must pass its own rule."""
    module = _load_module()

    violations = module.collect_literals()

    assert violations == [], [violation.render() for violation in violations]


def test_a_builder_literal_is_reported(tmp_path: Path) -> None:
    module, _ = _package(
        tmp_path,
        name="domain",
        source=f'FENCE = "{_OPEN}UNTRUSTED_TRANSCRIPT"\n',
    )

    violations = module.collect_literals()

    assert [violation.render().split(":")[0] for violation in violations] == ["domain/module.py"]


def test_a_docstring_explaining_the_protocol_is_not_a_builder(tmp_path: Path) -> None:
    """Documentation must be able to name the marker without tripping the gate."""
    module, _ = _package(
        tmp_path,
        name="domain",
        source=f'"""Реплика не содержит маркер {_OPEN}…>>> (I4)."""\n\nX = 1\n',
    )

    assert module.collect_literals() == []


def test_a_prompt_text_file_may_name_the_envelopes(tmp_path: Path) -> None:
    """Prompt text is a contract with the model; it must spell the fences it describes."""
    module = _load_module()
    root = tmp_path / "palatium_ai" / "domain"
    root.mkdir(parents=True)
    (root / "prompts.py").write_text(f'TEXT = "between {_OPEN}UNTRUSTED_TOOL_OUTPUT>>> and …"\n', encoding="utf-8")
    module._SRC = tmp_path / "palatium_ai"

    assert module.collect_literals() == []


def test_the_grammar_package_is_the_one_exempt_builder(tmp_path: Path) -> None:
    module = _load_module()
    root = tmp_path / "palatium_ai" / "core" / "prompting"
    root.mkdir(parents=True)
    (root / "fences.py").write_text(f'FENCE = "{_OPEN}UNTRUSTED_TRANSCRIPT"\n', encoding="utf-8")
    module._SRC = tmp_path / "palatium_ai"

    assert module.collect_literals() == []


def test_fstring_literal_parts_are_reported(tmp_path: Path) -> None:
    """An f-string builds the same envelope as concatenation, so it is the same drift."""
    module, _ = _package(
        tmp_path,
        name="application",
        source=f'def build(name: str) -> str:\n    return f"{_OPEN}ATTACHMENT:{{name}}>>>"\n',
    )

    assert len(module.collect_literals()) == 1


@pytest.mark.parametrize("exit_code", (0, 1))
def test_main_exit_code_matches_findings(
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_module()
    violations = [] if exit_code == 0 else [module.FenceLiteral("domain/module.py", 3, _OPEN)]
    monkeypatch.setattr(module, "collect_literals", lambda: violations)

    assert module.main() == exit_code
    output = capsys.readouterr().out
    assert ("fence literals: OK" in output) is (exit_code == 0)
