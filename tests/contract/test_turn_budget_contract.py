# tests/contract/test_turn_budget_contract.py

"""SPEC-004 §10 п.4: the budget unit and its paperwork, pinned on synthetic turns.

The baseline fixture is one set of measurements; this file is the *contract* around it, so
a regression does not need a real log to fail:

* the unit is the whole turn (variant (b)) and the boundary is strict;
* ``document_analysis``/``legal_compliance`` are reporting labels, not new intents, and
  resolve to the rows that carry the owner's numbers;
* a case that is not scrubbed, or measured on another unit, cannot load at all.
"""

from __future__ import annotations

from typing import get_args

import pytest

from pydantic import ValidationError

from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.turn_budget import (
    TARGET_INTENT_ROWS,
    ReportTarget,
    TurnHopCase,
    TurnHopFixture,
    TurnHopMeta,
    ceilings_for,
    judge_case,
    target_intents,
)
from palatium_ai.domain.policies.turn_budget import BUDGET_AXES, TurnBudgetCeilings, judge_turn
from palatium_ai.domain.policies.types import TaskKind

_CEILINGS = TurnBudgetCeilings(max_llm_calls=6, latency_budget_ms=25_000, max_cost_usd=0.03)


def _case(**overrides: object) -> TurnHopCase:
    raw: dict[str, object] = {
        "case_id": "synthetic_01",
        "observed_kind": "knowledge_request",
        "target_intent": "knowledge_request",
        "ms": 1_000,
        "calls": 1,
        "usd": 0.001,
        "fail": (),
    }
    raw.update(overrides)
    return TurnHopCase.model_validate(raw)


# --- the boundary -----------------------------------------------------------


def test_a_turn_exactly_at_its_ceilings_is_inside_the_budget() -> None:
    """The logged baseline flags ``7501 > 7500``, not ``7500`` — the comparison is strict."""
    verdict = judge_turn(_CEILINGS, llm_calls=6, total_ms=25_000, cost_usd=0.03)

    assert verdict.passed is True
    assert verdict.failed == ()


def test_one_call_over_the_ceiling_fails_only_the_calls_axis() -> None:
    verdict = judge_turn(_CEILINGS, llm_calls=7, total_ms=1_000, cost_usd=0.001)

    assert verdict.passed is False
    assert verdict.failed == ("calls",)


def test_one_millisecond_over_the_latency_ceiling_fails_only_latency() -> None:
    verdict = judge_turn(_CEILINGS, llm_calls=1, total_ms=25_001, cost_usd=0.001)

    assert verdict.failed == ("latency",)


def test_axes_are_reported_in_canonical_order() -> None:
    """The fixture stores ``fail`` in this order and the gate compares tuples exactly."""
    verdict = judge_turn(_CEILINGS, llm_calls=7, total_ms=25_001, cost_usd=0.04)

    assert verdict.failed == BUDGET_AXES == ("calls", "latency", "cost")


# --- reporting labels vs intents -------------------------------------------


def test_every_reporting_label_has_exactly_one_policy_row() -> None:
    assert set(TARGET_INTENT_ROWS) == set(target_intents()) == set(get_args(ReportTarget))


def test_every_mapped_row_exists_in_the_shipped_table() -> None:
    table = policy.shipped_policy()

    for target, kind in TARGET_INTENT_ROWS.items():
        assert kind in table.intents, target


def test_document_and_legal_labels_are_not_task_kinds() -> None:
    """§5: they are a ``ResponseShape``/domain, not an intent axis — no new TaskKind."""
    closed = set(get_args(TaskKind))

    assert "document_analysis" not in closed
    assert "legal_compliance" not in closed


def test_the_owner_numbers_land_on_the_rows_they_were_quoted_for() -> None:
    """Reporting labels resolve to base intent rows; expand raises via Continuity overlay.

    ``document_analysis`` → ``knowledge_request`` base (4 / 15s). The former (6 / 25s)
    pair is the ``transformation_budgets.expand`` overlay Continuity rebinds after remap
    — not the ordinary file-brief ceiling (alive expand-перепривязка).
    """
    document = ceilings_for("document_analysis")
    legal = ceilings_for("legal_compliance")
    expand = policy.turn_policy_for_transformation("knowledge_request", "expand")

    assert (document.max_llm_calls, document.latency_budget_ms) == (4, 15_000)
    assert (expand.max_llm_calls, expand.latency_budget_ms) == (6, 25_000)
    assert (legal.max_llm_calls, legal.latency_budget_ms) == (8, 30_000)
    assert document.max_cost_usd == legal.max_cost_usd == policy.shipped_policy().budgets.max_cost_usd_per_turn


def test_document_work_resolves_to_a_row_the_i2_overlay_covers() -> None:
    """A "document" label without the overlay would be document work with grounding=none."""
    overlay = policy.shipped_policy().grounding_overlay.intents

    assert TARGET_INTENT_ROWS["document_analysis"] in overlay
    assert policy.grounding_floor(TARGET_INTENT_ROWS["document_analysis"], resolved_attachment=True) == "required"


def test_the_clarification_row_allows_the_classifier_call_it_already_paid() -> None:
    ceilings = ceilings_for("clarification_needed")

    assert ceilings.max_llm_calls == 1
    assert ceilings.latency_budget_ms == 1_200


def test_response_formatting_is_route_plus_writer() -> None:
    """The minimum pipeline plus the reserved Intent retry (D9-2), not the minimum alone.

    R1 reserve: the row allows a third call so one label retry can land. The retry is
    gated closed until D10 measures it (``intent_retry``), so the reserve is room, not
    spend — a turn that never retries still stops at route + writer.
    """
    ceilings = ceilings_for("response_formatting")

    assert ceilings.max_llm_calls == 3
    assert ceilings.latency_budget_ms == 3_000


def test_a_case_is_judged_by_its_target_not_by_what_the_log_said() -> None:
    """``identity_01`` was classified as knowledge work; the verdict is against identity."""
    misclassified = _case(observed_kind="knowledge_request", target_intent="identity_question", ms=7_317, calls=7)

    assert judge_case(misclassified).failed == ("calls", "latency")


# --- artefact hygiene -------------------------------------------------------


def test_fail_axes_must_be_recorded_in_canonical_order() -> None:
    with pytest.raises(ValidationError, match="order"):
        _case(fail=("latency", "calls"))


def test_a_duplicated_axis_is_not_a_verdict() -> None:
    with pytest.raises(ValidationError, match="duplicated"):
        _case(fail=("calls", "calls"))


def test_an_unknown_reporting_label_cannot_load() -> None:
    with pytest.raises(ValidationError):
        _case(target_intent="document")


def test_a_non_task_kind_cannot_be_an_observed_kind() -> None:
    """``observed_kind`` is a fact from the log, so it must be a classifier output."""
    with pytest.raises(ValidationError):
        _case(observed_kind="document_analysis")


def test_an_unscrubbed_snapshot_cannot_load() -> None:
    with pytest.raises(ValidationError):
        TurnHopMeta.model_validate(
            {
                "source": "agent.turn.hops",
                "date": "2026-11-19",
                "unit": "all_llm_calls",
                "unit_note": "attempts: every chat request of the turn, retries included",
                "scrubbed": False,
                "baseline": "pre-fix",
            }
        )


def test_a_snapshot_measured_on_another_unit_cannot_load() -> None:
    with pytest.raises(ValidationError):
        TurnHopMeta.model_validate(
            {
                "source": "agent.turn.hops",
                "date": "2026-11-19",
                "unit": "answer_path_calls",
                "unit_note": "the derived counter nobody logs",
                "scrubbed": True,
                "baseline": "pre-fix",
            }
        )


def test_a_snapshot_without_a_unit_note_cannot_load() -> None:
    """``unit`` alone is not provenance: two snapshots on the same unit can still have been
    measured differently, so the sentence saying *how* is a required field (SPEC-004 §8).
    """
    with pytest.raises(ValidationError):
        TurnHopMeta.model_validate(
            {
                "source": "agent.turn.hops",
                "date": "2026-11-19",
                "unit": "successful_calls",
                "scrubbed": True,
                "baseline": "pre-fix",
            }
        )


def test_an_empty_snapshot_is_not_a_baseline() -> None:
    with pytest.raises(ValidationError):
        TurnHopFixture.model_validate(
            {
                "meta": {
                    "source": "agent.turn.hops",
                    "date": "2026-11-19",
                    "unit": "all_llm_calls",
                    "unit_note": "attempts: every chat request of the turn, retries included",
                    "scrubbed": True,
                    "baseline": "pre-fix",
                },
                "cases": [],
            }
        )
