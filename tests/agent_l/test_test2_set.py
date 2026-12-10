"""Integrity pin for the L-test2 acceptance set (owner step 0, 2026-12-08).

The grader is shared with L and is **not** changed here: the hash below equals the one in
``docs/agent_l_grader.sha256``. Only the case file is new, so this set can be graded by the
same deterministic checks without touching the frozen grader.

If this test fails, the test2 cases or the grader moved.
"""

from __future__ import annotations

import re

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_l import load_cases
from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST2_CASES = REPO_ROOT / "tests" / "fixtures" / "agent_l_test2" / "cases.jsonl"
PIN_FILE = REPO_ROOT / "docs" / "agent_l_test2.sha256"
PIN_RE = re.compile(r"^(?P<hash>[0-9a-f]{64})\s{2}(?P<path>\S+)$")
GRADER = "src/palatium_ai/application/agents/evals/agent_l/grader.py"


def _pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in PIN_FILE.read_text(encoding="utf-8").splitlines():
        match = PIN_RE.match(line.strip())
        if match is not None:
            pins[match.group("path")] = match.group("hash")
    return pins


@pytest.mark.parametrize("relpath", sorted(_pins()))
def test_pinned_artifact_hash_matches(relpath: str) -> None:
    # Canonical hash: a Windows CRLF checkout and a clean LF checkout agree (item 3).
    actual = sha256_canonical_file(REPO_ROOT / relpath)
    assert actual == _pins()[relpath], f"{relpath} changed; the test2 set is frozen"


def test_test2_reuses_the_frozen_grader() -> None:
    """Same grader file, same bytes: a second set must not fork the checks."""
    pins = _pins()
    assert GRADER in pins
    legacy = {}
    for line in (REPO_ROOT / "docs" / "agent_l_grader.sha256").read_text(encoding="utf-8").splitlines():
        match = PIN_RE.match(line.strip())
        if match is not None:
            legacy[match.group("path")] = match.group("hash")
    assert pins[GRADER] == legacy[GRADER]


def test_test2_set_shape_is_frozen() -> None:
    cases = load_cases(TEST2_CASES)
    assert len(cases) == 40
    assert {case["split"] for case in cases} == {"test2"}
    ids = {int(str(case["id"])[1:]) for case in cases}
    assert ids == set(range(61, 101))
    for case in cases:
        assert case["checks"], f"{case['id']} has no checks"
        assert int(case["turn"]) >= 1
        assert case["state"] in {"no_file", "thread_files"}
        assert case["sed"] in {"valid", "expired"}


def test_test2_covers_every_required_class() -> None:
    """Owner's composition rule: profile, files, objection, code, documents."""
    dialogs = {str(case["dialog"]) for case in load_cases(TEST2_CASES)}
    assert {"p_role", "p_post", "p_dept_colloquial", "p_contacts_typo", "p_self_summary"} <= dialogs
    assert {"f_extract", "f_analysis", "f_control", "f_objection", "f_three", "f_summary"} <= dialogs
    assert {"c_code", "c_interactive"} <= dialogs
    assert {"d_letter"} <= dialogs
