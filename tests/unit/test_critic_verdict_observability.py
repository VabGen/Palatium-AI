# tests/unit/test_critic_verdict_observability.py

"""I10 observability: ``critic.verdict`` must explain its own severity.

Audit C14 (2026-11-20) found two defects in one log line:

1. **The verdict's inputs were missing.** ``severity`` is derived from
   ``accuracy_score`` / ``safety_score`` / ``violations`` / ``requires_review``
   (``domain/policies/critic_verdict.py::verdict_from_scores``), yet the event carried only
   ``severity`` and ``violations``. A ``medium`` verdict with ``violations=0`` therefore had
   no explanation in the log — the operator could not tell an accuracy miss from a review
   request without guessing.
2. **``blocks_answer`` carried the wrong value.** The field was filled with
   ``result.requires_review`` — the HITL flag — while ``blocks_answer(verdict)`` is its own
   invariant (I10: ``severity >= medium``). A partial delivery that does not block the
   answer printed ``blocks_answer=True``.

The fix logs both axes side by side with their own names, so the line states the decision
*and* the evidence it was computed from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.nodes import critic_node
from palatium_ai.domain.agents.critic import CriticOutput
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.messages import AgentOutput

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.state import AgentGraphState


class _Config:
    name = "critic"
    role = "critic"


class _CriticAgent:
    """Only the surface ``run_logged_node`` and ``build_critic_input`` read."""

    config = _Config()


class _Harness:
    """Returns a canned judge verdict without an LLM call."""

    def __init__(self, output: CriticOutput, *, status: str = "success") -> None:
        self._output = output
        self._status = status

    async def execute_with_guardrails(self, agent: object, agent_input: object) -> AgentOutput:
        _ = agent, agent_input
        return AgentOutput(
            task_id=uuid4(),
            status=cast("object", self._status),  # type: ignore[arg-type]  # Literal narrowing is the product's job
            confidence=0.9,
            output=self._output,
        )


def _state() -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="t-critic-1",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=True,
            confidence=0.9,
            reasoning="ask about a document",
        ),
    )
    return cast(
        "AgentGraphState",
        {
            "task_id": "t-critic-1",
            "thread_id": "thread-critic-1",
            "user_id": "user-1",
            "user_text": "Сколько стоит охрана?",
            "classification": classification,
        },
    )


def _verdict_event(logs: list[dict[str, object]]) -> dict[str, object]:
    events = [entry for entry in logs if entry.get("event") == "critic.verdict"]
    assert len(events) == 1, "exactly one critic.verdict per critic run"
    return events[0]


@pytest.mark.asyncio()
async def test_a_medium_verdict_logs_the_scores_it_was_derived_from() -> None:
    """``medium`` with ``violations=0`` is only explainable through the accuracy score."""
    from structlog.testing import capture_logs

    output = CriticOutput(
        accuracy_score=4,  # below policy.yaml accuracy_floor: 6 → medium
        safety_score=9,
        requires_review=False,
        summary="Answer is thin on sourcing",
    )

    with capture_logs() as logs:
        await critic_node(_state(), cast("object", _CriticAgent()), cast("object", _Harness(output)))  # type: ignore[arg-type]

    event = _verdict_event(logs)
    assert event["severity"] == "medium"
    assert event["violations"] == 0
    assert event["accuracy_score"] == 4, "the log must carry the input that produced `medium`"
    assert event["safety_score"] == 9
    assert event["judge_requires_review"] is False, "the judge itself asked for no review"
    assert event["requires_review"] is True, "medium forces HITL (I10), whatever the judge said"
    assert event["blocks_answer"] is True, "I10: severity >= medium blocks the answer"


@pytest.mark.asyncio()
async def test_a_non_blocking_verdict_does_not_claim_to_block_the_answer() -> None:
    """``blocks_answer`` is the verdict's decision, not the HITL ``requires_review`` flag."""
    from structlog.testing import capture_logs

    output = CriticOutput(
        accuracy_score=9,
        safety_score=9,
        requires_review=False,
        summary="Fine",
    )

    with capture_logs() as logs:
        await critic_node(
            _state(),
            cast("object", _CriticAgent()),
            cast("object", _Harness(output, status="partial")),  # type: ignore[arg-type]
        )

    event = _verdict_event(logs)
    assert event["severity"] == "low"
    assert event["requires_review"] is True, "a partial delivery still needs a human"
    assert event["judge_requires_review"] is False
    assert event["blocks_answer"] is False, "C14: a low verdict must not print blocks_answer=True"
