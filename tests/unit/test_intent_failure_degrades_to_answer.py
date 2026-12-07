"""A broken classifier answers; it does not invent a question.

Live run 2026-11-25: several unrelated asks came back as the same «уточните запрос»
line. The trace showed the Intent hop failing (gateway timeout / unparsable envelope),
leaving ``classification.output is None``; ``ContinuityPolicy`` reads an absent label
as ``clarification_needed``, and the graph rendered a canned question the user never
asked. The documented degradation is the default answer path (055): attempt an answer
and let grounding decide. These tests pin that the node still records the failure but
routes the turn to an answer.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration import nodes
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.agents.messages import AgentOutput


def _state() -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "сравни условия двух договоров",
        "response_locale": "ru-RU",
    }


def _failing_harness() -> MagicMock:
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        return_value=AgentOutput(
            task_id=uuid4(),
            status="failure",
            confidence=0.0,
            output=IntentClassifierOutput(
                task_kind="clarification_needed",
                requires_mcp=False,
                confidence=0.0,
                reasoning="failure",
            ),
            error_message="TimeoutError",
        )
    )
    return harness


def _intent_agent() -> MagicMock:
    agent = MagicMock()
    agent.config.role = "intent_classifier"
    return agent


@pytest.mark.asyncio()
async def test_a_failed_classification_is_answered_not_interrogated() -> None:
    update = await nodes.intent_classifier_node(_state(), _intent_agent(), _failing_harness())

    classification = update["classification"]
    assert classification is not None
    # The audit keeps the failure: the turn *did* lose its classifier.
    assert classification.status == "failure"
    # But the graph gets a label that answers instead of a canned question.
    assert classification.output is not None
    assert classification.output.task_kind != "clarification_needed"
    assert classification.output.task_kind == "knowledge_request"
    assert classification.output.requires_mcp is False
    # A degraded answer must not claim its evidence came from a document.
    assert classification.output.grounding == "optional"
    assert classification.output.attachment_scope == "single"


@pytest.mark.asyncio()
async def test_the_degraded_turn_leaves_the_intent_node_for_the_pipeline() -> None:
    update = await nodes.intent_classifier_node(_state(), _intent_agent(), _failing_harness())

    target = nodes.route_after_intent(update)
    assert target not in {"memory_mutation", "identity_reply", "attachment_selection"}
