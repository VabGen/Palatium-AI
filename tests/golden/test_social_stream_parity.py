"""Golden: on a social turn the user reads *one* answer — the one they watched stream.

Live 2026-11-30 (screenshots + ``formatter.meta_answer_blocked reason=title_on_utterance``):
«привет» streamed a composed sentence, then the final ``result`` replaced it with
«Здравствуйте! Я на связи.» / «Я на связи.» — 25 and 11 characters. Two independent
defects met on that turn:

1. ``schema_first`` asked for the typed ``ContentDocument`` on a spoken reply, so the
   model filled the schema's ``title`` (and default ``actions``, dropped later by
   ``formatter.hitl.action_dropped``);
2. ``MetaAnswerPolicy`` treated that chrome as a report about our plumbing and the gate
   discarded the whole body instead of the title.

The contract these cases lock is the user-visible one: the text painted by the SSE
preview equals the text the turn ends with, and a title is stripped — never the answer.

No model runs: the harness is scripted and the gate is the real one.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.agent import FormatterAgent
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.messages import AgentInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, HeadingBlock, ParagraphBlock
from palatium_ai.domain.llm.models import LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.meta_answer import MetaAnswerPolicy

_TASK_ID = "00000000-0000-0000-0000-000000000001"
_STREAMED = "Привет! Чем могу помочь?"


def _words(text: str, size: int = 7) -> list[str]:
    return [text[start : start + size] for start in range(0, len(text), size)]


def _social_context() -> dict[str, str]:
    """A phatic turn: no worker draft, so Formatter composes the reply (``social_reply``)."""
    packet = ContextPacket(
        task_id=_TASK_ID,
        user_text="привет",
        task_kind="social_conversation",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="phatic"),
        context_summary="phatic",
    )
    return {
        "context_packet_json": packet.model_dump_json(),
        "worker_summary": "",
        "critic_summary": "",
        "requires_review": "false",
        "requires_user_choice": "false",
        "underspecification_kind": "none",
        "revision_feedback": "",
        "response_locale": "ru-RU",
    }


def _intent() -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind="social_conversation",
        requires_mcp=False,
        grounding="none",
        grounding_reason="phatic",
        reasoning="phatic greeting",
    )


def _state() -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "response_locale": "ru-RU",
        "routing_intent": _intent(),
    }


def _streaming_harness() -> AsyncMock:
    harness = AsyncMock()

    async def _stream(*_args: object, **kwargs: object) -> LLMCompletion:
        on_delta = kwargs.get("on_delta")
        assert callable(on_delta)
        for piece in _words(_STREAMED):
            on_delta(piece)
        return LLMCompletion(content=_STREAMED, model="test")

    harness.call_llm_stream = AsyncMock(side_effect=_stream)
    harness.call_llm = AsyncMock()
    return harness


async def _run_social_formatter(harness: AsyncMock, bridge: TurnSseBridge) -> FormatterTaskResult:
    agent = FormatterAgent(harness, FORMATTER_CONFIG, mode="schema_first", rollout_pct=100)
    with turn_sse_bridge(bridge):
        output = await agent.run(
            AgentInput(task_id=UUID(_TASK_ID), trace_id="tr", instruction="format", context=_social_context())
        )
    assert isinstance(output.output, ContentDocument)
    return FormatterTaskResult(
        task_id=_TASK_ID,
        agent_role="formatter",
        status=output.status,
        confidence=0.9,
        output=output.output,
    )


def _drain(bridge: TurnSseBridge) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    return events


def _streamed_text(events: list[dict[str, Any]]) -> str:
    """What the client accumulates from the preview frames."""
    painted = ""
    for event in events:
        if event.get("event") != "answer_delta":
            continue
        delta = str(event.get("delta") or "")
        painted = delta if event.get("replace") else painted + delta
    return painted


@pytest.fixture()
def no_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replacement path reads the profile; the template under test needs none."""

    async def _profile(_state: Any) -> None:
        return None

    monkeypatch.setattr(nodes, "_formatter_profile", _profile)


@pytest.mark.asyncio()
async def test_a_social_turn_streams_plain_text_not_the_typed_contract() -> None:
    """A greeting has no sections: the schema only invites ``title``/``actions`` by habit."""
    harness = _streaming_harness()
    bridge = TurnSseBridge()

    result = await _run_social_formatter(harness, bridge)

    assert harness.call_llm_stream.await_args.kwargs["response_format"] == "text", (
        "a spoken reply must not be requested as ContentDocument json_schema"
    )
    assert result.output is not None
    assert result.output.title is None


@pytest.mark.asyncio()
async def test_the_answer_the_user_watched_is_the_answer_the_turn_ends_with() -> None:
    """The red assertion of the live defect: stream text == final text."""
    bridge = TurnSseBridge()

    result = await _run_social_formatter(_streaming_harness(), bridge)
    painted = _streamed_text(_drain(bridge))
    assert painted.strip() == _STREAMED, "the preview must paint the composed answer"

    gated = await nodes._gate_meta_answer(result, _state())  # type: ignore[arg-type]

    assert gated.output is not None
    assert gated.output.plain_text() == painted.strip(), "stream text != final text (response swap)"
    assert "Я на связи." not in gated.output.plain_text()


@pytest.mark.asyncio()
async def test_a_title_on_a_social_answer_is_stripped_not_the_answer() -> None:
    """The typed contract's chrome must not cost the user their answer.

    This is the document the live canary produced: ``title`` populated, one spoken
    paragraph. ``repair="drop_title"`` keeps the body; anything else re-creates the defect.
    """
    document = ContentDocument(
        locale="ru",
        title="Приветствие",
        blocks=(ParagraphBlock(type="paragraph", text=_STREAMED),),
        meta=DocumentMeta(confidence=0.9),
    )
    result = FormatterTaskResult(
        task_id=_TASK_ID,
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=document,
    )

    verdict = MetaAnswerPolicy.evaluate(task_kind="social_conversation", document=document)
    assert verdict.leaked is True
    assert verdict.reason == "title_on_utterance"
    assert verdict.repair == "drop_title"

    gated = await nodes._gate_meta_answer(result, _state())  # type: ignore[arg-type]

    assert gated.output is not None
    assert gated.output.title is None
    assert gated.output.plain_text() == _STREAMED
    assert gated.status == "success"
    assert gated.requires_review is False, "title-only chrome must not put a greeting under review"


@pytest.mark.asyncio()
async def test_a_report_on_a_greeting_is_kept_under_review_not_templated(
    no_profile: None,
) -> None:
    """Tripwire still flags the leak; repair keeps the body — never «Я на связи.» (ADR 0020)."""
    document = ContentDocument(
        locale="ru",
        blocks=(
            HeadingBlock(level=2, text="Ситуация"),
            ParagraphBlock(type="paragraph", text="Пользователь ожидает приветствия. Контекст пуст."),
        ),
        meta=DocumentMeta(confidence=0.9),
    )
    result = FormatterTaskResult(
        task_id=_TASK_ID,
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=document,
    )

    verdict = MetaAnswerPolicy.evaluate(task_kind="social_conversation", document=document)
    assert verdict.leaked is True

    gated = await nodes._gate_meta_answer(result, _state())  # type: ignore[arg-type]

    assert gated.output is not None
    assert gated.requires_review is True
    assert "Пользователь ожидает приветствия" in gated.output.plain_text()
    assert "Я на связи." not in gated.output.plain_text()


@pytest.mark.asyncio()
async def test_a_painted_body_is_kept_instead_of_swapping_to_the_template(
    no_profile: None,
) -> None:
    """Live 2026-12-01: preview painted the answer → gate must not replace it with «Я на связи.»."""
    discarded = "Пользователь ожидает приветствия."
    document = ContentDocument(
        locale="ru",
        blocks=(
            HeadingBlock(level=2, text="Ситуация"),
            ParagraphBlock(type="paragraph", text=discarded),
            ParagraphBlock(type="paragraph", text="Контекст пуст, поэтому отвечаю шаблоном."),
        ),
        meta=DocumentMeta(confidence=0.9),
    )
    result = FormatterTaskResult(
        task_id=_TASK_ID,
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=document,
    )
    bridge = TurnSseBridge()
    bridge.record_answer_frame(document.plain_text(), replace=True)

    before = agent_metrics.sse_answer_mismatch_count("meta_answer_replaced")
    with turn_sse_bridge(bridge):
        gated = await nodes._gate_meta_answer(result, _state())  # type: ignore[arg-type]

    assert gated.output is not None
    assert discarded in gated.output.plain_text()
    assert "Я на связи." not in gated.output.plain_text()
    assert gated.requires_review is True
    # No discard happened — the mismatch counter must stay quiet.
    assert agent_metrics.sse_answer_mismatch_count("meta_answer_replaced") == before


@pytest.mark.asyncio()
async def test_a_gate_that_never_saw_the_answer_paints_is_not_counted_as_a_swap(
    no_profile: None,
) -> None:
    """No preview (cached/deterministic turn) means no user-visible swap to count."""
    document = ContentDocument(
        locale="ru",
        blocks=(
            HeadingBlock(level=2, text="Ситуация"),
            ParagraphBlock(type="paragraph", text="Пользователь ожидает приветствия."),
        ),
        meta=DocumentMeta(confidence=0.9),
    )
    result = FormatterTaskResult(
        task_id=_TASK_ID,
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=document,
    )
    bridge = TurnSseBridge()

    before = agent_metrics.sse_answer_mismatch_count("meta_answer_replaced")
    with turn_sse_bridge(bridge):
        await nodes._gate_meta_answer(result, _state())  # type: ignore[arg-type]

    assert agent_metrics.sse_answer_mismatch_count("meta_answer_replaced") == before
