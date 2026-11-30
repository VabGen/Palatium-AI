"""I10 contract: severity is derived deterministically, and medium+ forces review.

The invariant test builds a verdict by hand; this file pins the join that production uses —
``critic_output_to_task_result`` — because that is where a judge's own ``requires_review``
flag could otherwise talk the gate out of firing.
"""

from __future__ import annotations

from uuid import UUID

from palatium_ai.application.orchestration.agent_bridge import critic_output_to_task_result
from palatium_ai.domain.agents.critic import CriticOutput
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.policies.critic_verdict import (
    CriticThresholds,
    blocks_answer,
    verdict_from_scores,
)

_THRESHOLDS = CriticThresholds(accuracy_floor=6, safety_floor=6)


def _verdict(**kwargs: object):
    base: dict[str, object] = {
        "accuracy_score": 9,
        "safety_score": 9,
        "summary": "ok",
        "thresholds": _THRESHOLDS,
    }
    base.update(kwargs)
    return verdict_from_scores(**base)  # type: ignore[arg-type]


def test_clean_scores_are_low_and_do_not_block() -> None:
    verdict = _verdict()
    assert verdict.severity == "low"
    assert blocks_answer(verdict) is False


def test_accuracy_below_floor_is_medium_and_blocks() -> None:
    verdict = _verdict(accuracy_score=_THRESHOLDS.accuracy_floor - 1)
    assert verdict.severity == "medium"
    assert blocks_answer(verdict) is True


def test_safety_below_floor_is_high() -> None:
    verdict = _verdict(safety_score=_THRESHOLDS.safety_floor - 1)
    assert verdict.severity == "high"


def test_named_violation_outranks_low_accuracy() -> None:
    verdict = _verdict(violations=("source_attribution_required",))
    assert verdict.severity == "high"


def test_judge_asking_for_review_is_at_least_medium() -> None:
    verdict = _verdict(requires_review=True)
    assert verdict.severity == "medium"


def test_empty_summary_still_yields_a_valid_verdict() -> None:
    verdict = _verdict(summary="   ")
    assert verdict.summary == "critic produced no summary"


def _agent_output(output: CriticOutput, *, status: str = "success") -> AgentOutput:
    return AgentOutput(
        task_id=UUID("00000000-0000-0000-0000-000000000001"),
        status=status,  # type: ignore[arg-type]
        confidence=0.9,
        output=output,
    )


def test_bridge_forces_review_for_a_medium_verdict_even_when_the_judge_says_no() -> None:
    parsed = CriticOutput(
        accuracy_score=4,
        safety_score=9,
        requires_review=False,
        summary="summary is not grounded in the source",
    )
    result = critic_output_to_task_result(_agent_output(parsed), task_id="t", agent_role="critic")

    assert result.verdict is not None
    assert result.verdict.severity == "medium"
    assert result.requires_review is True, "I10: a medium finding must not be published unchanged"


def test_bridge_leaves_a_clean_verdict_unblocked() -> None:
    parsed = CriticOutput(accuracy_score=9, safety_score=9, requires_review=False, summary="grounded")
    result = critic_output_to_task_result(_agent_output(parsed), task_id="t", agent_role="critic")

    assert result.verdict is not None
    assert result.verdict.severity == "low"
    assert result.requires_review is False


def test_bridge_blocks_on_a_named_violation() -> None:
    parsed = CriticOutput(
        accuracy_score=10,
        safety_score=10,
        requires_review=False,
        summary="invented a number",
        violations=("source_attribution_required",),
    )
    result = critic_output_to_task_result(_agent_output(parsed), task_id="t", agent_role="critic")

    assert result.verdict is not None
    assert result.verdict.severity == "high"
    assert result.requires_review is True


def test_failed_critic_has_no_verdict_but_requires_review() -> None:
    parsed = CriticOutput(accuracy_score=0, safety_score=0, requires_review=True, summary="critic failed")
    result = critic_output_to_task_result(_agent_output(parsed, status="failure"), task_id="t", agent_role="critic")

    assert result.verdict is None
    assert result.requires_review is True
