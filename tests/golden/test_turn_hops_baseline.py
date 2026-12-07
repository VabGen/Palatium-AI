# tests/golden/test_turn_hops_baseline.py

"""SPEC-004 §8: the 18-turn baseline «было → стало» replayed, not remembered.

The snapshot was read out of the 2026-11-18 ``agent.turn.hops`` log (identifiers dropped)
and is frozen here as the **pre-fix** baseline: 5 turns inside their ceilings, 13 over.
The test's subject is the evaluator, not the product — it proves that the numbers stored
in the artefact are exactly the verdict the **ceilings pinned in that artefact** give
them (``meta.ceilings``). A fixed system produces a *new* file; this one is never
rewritten, or the "before" half of the comparison disappears and the table becomes an
opinion again.

Why the ceilings are pinned there and not read from the shipped table: the fix itself is
allowed to move a ceiling — ADR 0020 raised ``social_conversation.max_llm_calls`` 1 → 2
so a live phatic turn can reach the writer. Judged by today's table, ``social_01..03``
(the three pre-fix turns that were over **1** call) would silently stop being findings,
i.e. the "after" half would rewrite the "before" half. Pinning the pre-fix rows keeps the
numbers historical and keeps the gate strict for the half that is *not* history: a
snapshot that pins no ceilings is judged by the shipped table, and any drift is a red.

``observed_kind`` is a fact from the log, ``target_intent`` the owner's routing decision
(§10 п.4). The test never derives one from the other: a turn can only be over budget
against the route it *should* have taken, not against the route it happened to take.

Unit caveat: the pre-fix meter logged **successful** calls only (``unit=successful_calls``),
while the current one counts every request. The fixture says so in ``meta.unit_note``, and
a post-guard snapshot is a *new* file with ``unit=all_llm_calls`` — never an overwrite.
"""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from palatium_ai.application.orchestration.turn_budget import (
    TARGET_INTENT_ROWS,
    EvaluatedCase,
    TurnHopCase,
    TurnHopFixture,
    TurnHopMeta,
    evaluate_cases,
    evaluate_fixture,
    load_turn_hop_fixture,
    summarize,
    target_intents,
)
from palatium_ai.domain.policies.turn_budget import TurnBudgetCeilings

_FIXTURE_PATH = Path(__file__).with_name("fixtures") / "turn_hops_2026-11-18.json"
_FIXTURE: TurnHopFixture = load_turn_hop_fixture(_FIXTURE_PATH)
_EVALUATED = evaluate_fixture(_FIXTURE)


def test_the_snapshot_is_pinned_to_the_successful_calls_unit() -> None:
    """§10 п.4: the pre-fix meter logged **successful** calls, so a snapshot taken from it
    is not directly comparable with a post-guard one. The unit is pinned in the artefact
    precisely so the two never get subtracted from each other by accident.
    """
    assert _FIXTURE.meta.unit == "successful_calls"
    assert "pre-fix meter counted successful calls" in _FIXTURE.meta.unit_note
    assert _FIXTURE.meta.source == "agent.turn.hops"
    assert _FIXTURE.meta.baseline == "pre-fix"


def test_the_snapshot_carries_no_identifiers() -> None:
    """040: an artefact keeps measurements. A ``thread_id``/``task_id``/``trace_id`` in the
    file would turn a baseline into a pointer back to the conversation.
    """
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    dumped = json.dumps(raw)

    for forbidden in ("thread_id", "task_id", "trace_id", "user_id"):
        assert forbidden not in dumped, forbidden


def test_case_ids_are_unique_and_every_case_labels_a_known_target() -> None:
    ids = [case.case_id for case in _FIXTURE.cases]

    assert len(ids) == len(set(ids))
    assert all(case.target_intent in TARGET_INTENT_ROWS for case in _FIXTURE.cases)
    assert set(TARGET_INTENT_ROWS) == set(target_intents())


@pytest.mark.parametrize("evaluated", _EVALUATED, ids=[item.case_id for item in _EVALUATED])
def test_each_recorded_verdict_is_exactly_what_the_pinned_ceilings_judge(evaluated: EvaluatedCase) -> None:
    """The gate: not "roughly over budget", but the same axes in the same order — under the
    ceilings this snapshot pins. Editing a number in the file is a red here.
    """
    assert evaluated.matches is True, (
        f"{evaluated.case_id}: verdict differs from the recorded baseline — "
        "an edit changed a turn's verdict; record a *new* snapshot instead"
    )
    recorded = next(case for case in _FIXTURE.cases if case.case_id == evaluated.case_id)
    assert evaluated.verdict.failed == recorded.fail


def test_the_baseline_is_five_pass_thirteen_fail() -> None:
    """The headline the spec quotes. A change here is a change of the baseline's meaning."""
    summary = summarize(_EVALUATED)

    assert summary.total == 18
    assert summary.passed == 5
    assert summary.failed == 13
    assert summary.mismatched == ()


def test_each_axis_is_counted_once_per_failing_turn() -> None:
    """11 turns over the call ceiling, 11 over latency, 2 over cost — the §8 evidence."""
    summary = summarize(_EVALUATED)

    assert summary.failed_by_axis == {"calls": 11, "latency": 11, "cost": 2}


def test_the_cheapest_turns_pass_and_the_noisiest_do_not() -> None:
    """A sanity guard on the snapshot itself: 15 calls / $0.059 cannot be a compliant turn."""
    by_id = {case.case_id: case for case in _FIXTURE.cases}

    assert by_id["doc_05"].calls == 15
    assert by_id["doc_05"].usd > 0.03
    assert by_id["doc_03"].fail == ()
    assert by_id["work_06"].calls == 7


# ---------------------------------------------------------------------------------------
# The pin itself must be load-bearing, not decorative.
# ---------------------------------------------------------------------------------------


def test_the_pinned_ceilings_are_the_pre_fix_table() -> None:
    """Transcribed from SPEC-004 §3 as it stood when the snapshot was recorded (18.11).

    Locked so the red is not "fixed" by editing the pin: raising ``social`` to today's 2
    would erase the three findings the whole §8 exercise exists to count.
    """
    pinned = _FIXTURE.meta.ceilings

    assert pinned is not None, "a pre-fix snapshot must pin the table it was measured against"
    expected = {
        "social_conversation": TurnBudgetCeilings(max_llm_calls=1, latency_budget_ms=1500, max_cost_usd=0.03),
        "identity_question": TurnBudgetCeilings(max_llm_calls=1, latency_budget_ms=800, max_cost_usd=0.03),
        "capability_discovery": TurnBudgetCeilings(max_llm_calls=1, latency_budget_ms=2000, max_cost_usd=0.03),
        "clarification_needed": TurnBudgetCeilings(max_llm_calls=1, latency_budget_ms=1200, max_cost_usd=0.03),
        "knowledge_request": TurnBudgetCeilings(max_llm_calls=6, latency_budget_ms=25000, max_cost_usd=0.03),
        "document_analysis": TurnBudgetCeilings(max_llm_calls=6, latency_budget_ms=25000, max_cost_usd=0.03),
    }
    assert pinned == expected


def test_the_shipped_table_alone_would_rewrite_the_baseline() -> None:
    """Proof the pin is load-bearing: shipped-table edits move the verdicts.

    ADR 0020 raised ``social_conversation`` 1 → 2, so ``social_01..03`` are no longer over
    the call ceiling. D11 raised ``capability_discovery`` 1 → 4 (its writer was unreachable
    by construction), so ``capability_01`` stops failing as well. Alive expand-перепривязка
    tightened base ``knowledge_request`` to 4/15s (expand overlay keeps 6/25s), so
    ``doc_03..05`` also drift vs the pre-fix pin. That drift is absorbed by the pin —
    and this test is what makes it visible instead of hidden.
    """
    shipped = evaluate_cases(_FIXTURE.cases)
    rewritten = summarize(shipped)

    assert rewritten.mismatched == (
        "social_01",
        "social_02",
        "social_03",
        "capability_01",
        "doc_03",
        "doc_04",
        "doc_05",
    )
    assert rewritten.failed_by_axis["calls"] == 9


def test_a_snapshot_without_pinned_ceilings_is_judged_by_the_shipped_table() -> None:
    """A post-fix snapshot must not be able to pin a comfortable table of its own."""
    fixture = TurnHopFixture(
        meta=TurnHopMeta(
            source="agent.turn.hops",
            date="2026-12-01",
            unit="all_llm_calls",
            unit_note="every request, post-guard",
            scrubbed=True,
            baseline="post-fix",
        ),
        cases=(
            TurnHopCase(
                case_id="social_post",
                observed_kind="social_conversation",
                target_intent="social_conversation",
                ms=1000,
                calls=4,
                usd=0.001,
                fail=(),
            ),
        ),
    )

    (evaluated,) = evaluate_fixture(fixture)

    assert evaluated.verdict.failed == ("calls",), "4 calls is over the shipped ceiling of 3"
    assert evaluated.matches is False, "a fresh snapshot whose verdict drifts is a finding"


def test_a_partly_pinned_snapshot_is_rejected_at_load() -> None:
    """Half history, half today: a label without a pinned ceiling would be judged by the
    shipped table inside the same file, so the artefact refuses to load at all.
    """
    with pytest.raises(ValueError, match="does not pin"):
        TurnHopFixture(
            meta=TurnHopMeta(
                source="agent.turn.hops",
                date="2026-11-18",
                unit="successful_calls",
                unit_note="pre-fix meter counted successful calls",
                scrubbed=True,
                baseline="pre-fix",
                ceilings={"social_conversation": TurnBudgetCeilings(max_llm_calls=1, latency_budget_ms=1500, max_cost_usd=0.03)},
            ),
            cases=(
                TurnHopCase(
                    case_id="identity_hole",
                    observed_kind="knowledge_request",
                    target_intent="identity_question",
                    ms=1000,
                    calls=2,
                    usd=0.001,
                    fail=("calls",),
                ),
            ),
        )
