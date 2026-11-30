"""Early ``lead`` frame: what the turn understood, before any worker runs (A5).

The status line is a template over axes the classifier already chose — zero model calls.
These tests pin the two failure modes of such a frame: it must not appear on turns whose
answer is a card (nothing to narrate), and it must be emitted exactly once, before the
first worker hop, on a streaming turn only.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter.lead import emit_lead, lead_key
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.agents.messages import AgentOutput

# --- which turns get a sentence -------------------------------------------------------


@pytest.mark.parametrize(
    "kind",
    ("social_conversation", "identity_question", "clarification_needed", "capability_discovery"),
)
def test_card_turns_have_nothing_to_narrate(kind: str) -> None:
    assert lead_key(task_kind=kind) is None


def test_a_document_ask_names_the_attachment_work() -> None:
    assert lead_key(task_kind="knowledge_request", has_attachments=True) == "lead_document_analysis"


def test_an_explicit_form_outranks_the_presence_of_a_file() -> None:
    assert lead_key(task_kind="knowledge_request", response_shape="comparison_table", has_attachments=True) == "lead_comparison"
    assert lead_key(task_kind="knowledge_request", response_shape="plan", has_attachments=True) == "lead_plan"


def test_a_tool_route_names_search() -> None:
    assert lead_key(task_kind="tool_execution", requires_mcp=True) == "lead_search"


def test_a_plain_worker_turn_falls_back_to_the_generic_line() -> None:
    assert lead_key(task_kind="multi_step_workflow") == "lead_document_generic"


def test_a_formatting_turn_has_no_worker_to_describe() -> None:
    assert lead_key(task_kind="response_formatting") is None


# --- emission contract ----------------------------------------------------------------


def test_no_streaming_turn_means_no_status_line() -> None:
    emit_lead(task_kind="knowledge_request", locale="ru-RU", has_attachments=True)


def test_the_frame_is_emitted_once_and_is_not_an_answer() -> None:
    bridge = TurnSseBridge(stream_contract="structured_incremental")

    with turn_sse_bridge(bridge):
        emit_lead(task_kind="knowledge_request", locale="ru-RU", has_attachments=True)
        emit_lead(task_kind="knowledge_request", locale="ru-RU", has_attachments=True)

    events = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    assert [event["event"] for event in events] == ["lead"]
    assert events[0]["text"]
    # The status line is not user-visible answer content: it must not open the TTFT budget.
    assert bridge.has_emitted_answer is False
    assert bridge.sse_ttft_recorded is False


def test_the_line_follows_the_response_locale() -> None:
    bridge = TurnSseBridge(stream_contract="structured_incremental")

    with turn_sse_bridge(bridge):
        emit_lead(task_kind="knowledge_request", locale="en-US", has_attachments=True)

    event = bridge.queue.get_nowait()
    assert "document" in str(event["text"]).lower()


# --- the node emits it before the worker ---------------------------------------------


def _state() -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "разбери приложенный договор",
        "response_locale": "ru-RU",
    }


def _intent_harness() -> MagicMock:
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        return_value=AgentOutput(
            task_id=uuid4(),
            status="success",
            confidence=0.9,
            output=IntentClassifierOutput(
                task_kind="knowledge_request",
                requires_mcp=False,
                grounding="required",
                response_shape="document_analysis",
                confidence=0.9,
                reasoning="a file analysis ask",
            ),
        )
    )
    return harness


def _intent_agent() -> MagicMock:
    agent = MagicMock()
    agent.config.role = "intent_classifier"
    return agent


@pytest.mark.asyncio()
async def test_classification_emits_the_lead_before_the_next_node() -> None:
    """The frame leaves at classification time: no worker runs before that graph edge."""
    harness = _intent_harness()
    agent = _intent_agent()
    bridge = TurnSseBridge(stream_contract="structured_incremental")

    with turn_sse_bridge(bridge):
        update = await nodes.intent_classifier_node(_state(), agent, harness)

    first = bridge.queue.get_nowait()
    assert first["event"] == "lead"
    assert update["classification"] is not None
    # One call: the classifier itself. The lead added no model call of its own.
    assert harness.execute_with_guardrails.await_count == 1
    assert bridge.queue.empty()


@pytest.mark.asyncio()
async def test_the_node_keeps_classifying_without_a_stream() -> None:
    harness = _intent_harness()
    agent = _intent_agent()

    update = await nodes.intent_classifier_node(_state(), agent, harness)

    assert update["classification"] is not None
    assert harness.execute_with_guardrails.await_count == 1
