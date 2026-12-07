# tests/unit/test_conversation_hold_fixtures.py

"""Conversation-hold long-dialog eval: pins, class coverage, baseline vs ideal (ADR 0028)."""

from __future__ import annotations

import json

from typing import get_args

import pytest

from palatium_ai.application.agents.evals.conversation_hold.fixtures import (
    assert_baseline,
    assert_pins_match,
    baseline_path,
    build_baseline_report,
    load_all_dialogs,
    observe,
)
from palatium_ai.application.agents.evals.conversation_hold.policy import (
    CONVERSATION_HOLD_FIXTURE_FLOOR,
    CONVERSATION_HOLD_REVISIONS,
    ConversationHoldClass,
)


def test_conversation_hold_pins_floor_and_class_coverage() -> None:
    assert len(CONVERSATION_HOLD_REVISIONS) >= CONVERSATION_HOLD_FIXTURE_FLOOR
    assert_pins_match()
    dialogs = load_all_dialogs()
    assert len(dialogs) == len(CONVERSATION_HOLD_REVISIONS)
    assert {d.case_id for d in dialogs} == {r.case_id for r in CONVERSATION_HOLD_REVISIONS}
    covered = {d.hold_class for d in dialogs}
    assert covered == set(get_args(ConversationHoldClass))
    turn_taking = [d for d in dialogs if d.hold_class == "turn_taking"]
    assert len(turn_taking) >= 3, "stage 2 requires three distinct turn-taking activities"


@pytest.mark.parametrize(
    "dialog",
    load_all_dialogs(),
    ids=lambda d: d.case_id,
)
def test_conversation_hold_baseline_contract(dialog: object) -> None:
    """Current-code contract (``expected``) must hold after stage 1."""
    observation = observe(dialog)  # type: ignore[arg-type]
    assert_baseline(dialog, observation)  # type: ignore[arg-type]


def test_conversation_hold_baseline_report_matches_disk() -> None:
    """Pinned after-stage-3 baseline.json matches the live assembly report."""
    report = build_baseline_report()
    path = baseline_path()
    assert path.is_file(), f"missing baseline at {path} — run refresh with --baseline"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["suite"] == "conversation_hold"
    assert on_disk["totals"]["cases"] == report["totals"]["cases"]
    assert on_disk["totals"]["baseline_ok"] == report["totals"]["baseline_ok"]
    assert on_disk["totals"]["ideal_ok"] == report["totals"]["ideal_ok"]
    assert {case["case_id"] for case in on_disk["cases"]} == {case["case_id"] for case in report["cases"]}


def test_overflow_case_retains_early_constraint_after_compaction() -> None:
    """Stage 3: token budget + compaction must keep the early pin (I23)."""
    dialog = next(d for d in load_all_dialogs() if d.case_id == "ch_early_constraint_overflow")
    observation = observe(dialog)
    assert observation.baseline_ok is True
    assert observation.ideal_ok is True
    assert "PIN-OMEGA-9" in observation.retained
    assert observation.dialog_budget_tokens > 0


def test_turn_taking_activities_are_distinct() -> None:
    """Three turn-taking fixtures must not share the same opening ask (no single-scenario suite)."""
    openings = [d.turns[0]["content"] for d in load_all_dialogs() if d.hold_class == "turn_taking"]
    assert len(openings) == len(set(openings))
