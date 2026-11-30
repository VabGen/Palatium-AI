"""The ratchet file and its engine: shape, coverage, monotonicity.

This module does not belong to one invariant — it guards the mechanism that makes I1..I13
blocking one at a time. It loads ``scripts/check_invariant_ratchet.py`` **as the file it is**
(``scripts/`` is not an importable package), so the test and CI exercise the same code.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType

import pytest

from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "check_invariant_ratchet.py"


def _load_engine() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_invariant_ratchet", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    # ``dataclasses`` looks the module up in ``sys.modules`` while decorating; without this
    # registration the engine dies with ``AttributeError: 'NoneType' object has no __dict__``.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ratchet = _load_engine()


def test_shipped_ratchet_is_valid_and_backed_by_tests() -> None:
    ratified = ratchet.load_ratchet(ratchet.ROOT / ratchet.RATCHET_PATH)
    assert ratified, "the ratchet may grow but must never become empty — an empty gate is no gate"
    ratchet.validate_suite(ratified, tests_dir=ratchet.ROOT / ratchet.TESTS_DIR)


def test_every_invariant_has_its_own_test_module() -> None:
    """000 requires a test per invariant; the ratchet can only point at real files."""
    missing = [
        invariant
        for invariant in ratchet.INVARIANT_IDS
        if not ratchet.invariant_test_files(invariant, tests_dir=ratchet.ROOT / ratchet.TESTS_DIR)
    ]
    assert not missing, f"no test module for {missing} in {ratchet.TESTS_DIR}"


def test_removing_a_ratified_invariant_is_refused() -> None:
    with pytest.raises(ratchet.RatchetError):
        ratchet.check_monotonic(("I12",), ("I1", "I12"))


def test_adding_a_ratified_invariant_is_allowed() -> None:
    ratchet.check_monotonic(("I1", "I12"), ("I12",))


def test_first_introduction_has_nothing_to_compare() -> None:
    ratchet.check_monotonic(("I12",), None)


@pytest.mark.parametrize(
    "payload",
    (
        {"version": 2, "invariants": ["I12"]},
        {"version": 1, "invariants": []},
        {"version": 1, "invariants": ["I99"]},
        {"version": 1, "invariants": ["I12", "I12"]},
        {"version": 1, "invariants": "I12"},
        ["I12"],
    ),
)
def test_malformed_ratchet_files_are_rejected(tmp_path: Path, payload: object) -> None:
    path = tmp_path / "ratchet.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ratchet.RatchetError):
        ratchet.load_ratchet(path)


def test_the_shipped_ratchet_passes_the_gate_ci_runs() -> None:
    """The exact command CI runs (minus pytest): shape, suite coverage, monotonicity."""
    ratified = ratchet.check_file(base="HEAD")
    assert "I12" in ratified, "I12 is the seed of the ratchet and cannot be dropped"
