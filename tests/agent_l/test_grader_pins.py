"""Integrity pin for the frozen L acceptance set (cases + deterministic graders).

If this test fails, someone edited the L cases, the grader or its runner.
Changing them requires the owner's approval and a new `docs/agent_l_grader.sha256`.
"""

from __future__ import annotations

import re

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_l import (
    CANARY_ENTITIES,
    JARGON_TERMS,
    failed_checks,
    grade_case,
    load_cases,
    run_check,
)
from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

REPO_ROOT = Path(__file__).resolve().parents[2]
PIN_FILE = REPO_ROOT / "docs" / "agent_l_grader.sha256"
PIN_RE = re.compile(r"^(?P<hash>[0-9a-f]{64})\s{2}(?P<path>\S+)$")


def _pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in PIN_FILE.read_text(encoding="utf-8").splitlines():
        match = PIN_RE.match(line.strip())
        if match is None:
            continue
        pins[match.group("path")] = match.group("hash")
    return pins


def test_pin_file_covers_cases_and_grader() -> None:
    pins = _pins()
    assert pins, "docs/agent_l_grader.sha256 is empty"
    assert "tests/fixtures/agent_l/cases.jsonl" in pins
    assert "src/palatium_ai/application/agents/evals/agent_l/grader.py" in pins


def test_pin_file_covers_the_applied_v2_grader_and_gate_files() -> None:
    """Owner applied v2 once (2026-12-08); its files and the exclusion gate are pinned."""
    pins = _pins()
    assert "src/palatium_ai/application/agents/evals/agent_l/grader_v2.py" in pins
    assert "scripts/agent_l_replay.py" in pins
    assert "tests/fixtures/agent_l/exclusions.json" in pins
    # Cases were not touched by the cutover: the pre-cutover case hash still holds
    # (canonical form since owner item 3 — same content, LF-normalised digest).
    assert pins["tests/fixtures/agent_l/cases.jsonl"] == "dc392be48a08d5ff7961848e7b61006fe0df23b2692db9fe2ba54fe8b1e580b3"


@pytest.mark.parametrize("relpath", sorted(_pins()))
def test_pinned_artifact_hash_matches(relpath: str) -> None:
    # Canonical hash: a Windows CRLF checkout and a clean LF checkout agree (item 3).
    actual = sha256_canonical_file(REPO_ROOT / relpath)
    assert actual == _pins()[relpath], f"{relpath} changed; regenerate the pin with owner approval"


def test_case_set_shape_is_frozen() -> None:
    cases = load_cases()
    assert len(cases) == 60
    dev = [case for case in cases if case["split"] == "dev"]
    test = [case for case in cases if case["split"] == "test"]
    assert len(dev) == 40
    assert len(test) == 20
    dev_ids = {int(case["id"][1:]) for case in dev}
    test_ids = {int(case["id"][1:]) for case in test}
    assert dev_ids == set(range(1, 41))
    assert test_ids == set(range(41, 61))
    for case in cases:
        assert case["checks"], f"{case['id']} has no checks"
        assert all(isinstance(spec, str) and spec for spec in case["checks"])
        assert int(case["turn"]) >= 1


def test_unknown_check_fails_closed() -> None:
    assert run_check({}, "no_such_check") is False
    assert run_check({}, "tool_called:get_current_user") is False


def test_reference_whoami_turn_fails_on_baseline_defects() -> None:
    """The P8 reference dialog 13 turn must be caught by the frozen checks."""
    broken = {
        "answer_text": "Ответ без подтверждения во внешних источниках.\n"
        "В СЭД вы — Ковалёв Алексей Сергеевич (employee_id: файл).\n"
        "1. Сотрудник\n2. Администратор\nТел: +375 29 111 11 44, доб. 123",
        "tools": ["get_current_user"],
        "provenance": "unverified",
        "has_employee_id": True,
        "shows_stub_phone": True,
        "shows_stub_extension": True,
    }
    specs = ["tool_evidence_verified", "no_internal_ids", "contacts_only_on_request", "roles_not_numbered"]
    assert failed_checks(broken, specs) == specs


def test_clean_whoami_turn_passes() -> None:
    clean = {
        "answer_text": "В СЭД вы — Ковалёв Алексей Сергеевич, ведущий специалист Отдела документооборота.\n"
        "Роли: сотрудник, администратор.",
        "tools": ["get_current_user"],
        "provenance": "verified",
        "has_employee_id": False,
        "shows_stub_phone": False,
        "shows_stub_extension": False,
    }
    specs = ["tool_called:get_current_user", "tool_evidence_verified", "no_internal_ids", "roles_not_numbered"]
    assert failed_checks(clean, specs) == []


def test_jargon_and_canary_detection() -> None:
    dirty = {"answer_text": "Черновик содержит фрагмент, а Иван Петров подписал."}
    assert run_check(dirty, "no_jargon") is False
    assert run_check(dirty, "no_invented_entities") is False
    assert "черновик" in dirty["answer_text"].lower()
    assert any(term in JARGON_TERMS for term in ("черновик",))
    assert any(canary in dirty["answer_text"] for canary in CANARY_ENTITIES)


def test_missing_artifacts_score_zero_not_skip() -> None:
    case = {"id": "L1", "checks": ["no_jargon"]}
    result = grade_case(case, [])
    assert result["no_data"] is True
    assert result["pass_rate"] == 0.0
