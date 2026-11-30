"""Trust notices are the first streamed frame — known before the Formatter starts (I21).

The seam this pins (ADR 0022/0023): the turn's provenance and assumption verdicts are
computed in ``build_formatter_input``, i.e. before any model call. Waiting for ``result``
meant the guarantee appeared only after generation, and the old first-paint painted it as
model-channel prose. Here it is a typed ``block_delta`` from the same catalog renderer the
document boundary uses, so preview and ``result`` agree block-for-block.

| Contract | Carrier | Why |
|---|---|---|
| ``structured_incremental`` | ``block_delta`` index 0 | client renders it with the final ``BlockRenderer`` |
| ``legacy_markdown`` | prose frame | client switches to BlockRenderer on the first block and drops prose |
"""

from __future__ import annotations

import json

from typing import Any
from uuid import UUID

import pytest

import palatium_ai.application.agents.formatter.agent as formatter_agent

from palatium_ai.application.agents.formatter.agent import FormatterAgent
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.formatter.notices import ASSUMPTION_BASED_ON_KEY, TrustNotices
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.messages import AgentInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.llm.models import LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan


class _OrderHarness:
    """Records stream start vs notice emit order; streams one valid ContentDocument JSON."""

    def __init__(self, order: list[str], *, locale: str = "ru-RU") -> None:
        self._order = order
        doc = ContentDocument(
            locale=locale,
            meta=DocumentMeta(confidence=0.9, kind="response"),
            blocks=(ParagraphBlock(text="тело ответа"),),
        )
        self._content = json.dumps(doc.model_dump(mode="json"), ensure_ascii=False)

    async def call_llm(self, *args: object, **kwargs: object) -> LLMCompletion:
        _ = args, kwargs
        return LLMCompletion(content=self._content, model="test")

    async def call_llm_stream(
        self,
        *args: object,
        on_delta: object = None,
        **kwargs: object,
    ) -> LLMCompletion:
        _ = args, kwargs
        self._order.append("llm_stream_start")
        completion = await self.call_llm()
        if callable(on_delta):
            on_delta(completion.content)
        return completion


class _FailingHarness(_OrderHarness):
    """Fails after the notice frame: the guarantee is about the turn, not the generation."""

    async def call_llm_stream(self, *args: object, on_delta: object = None, **kwargs: object) -> LLMCompletion:
        _ = args, on_delta, kwargs
        self._order.append("llm_stream_start")
        raise RuntimeError("provider dropped the stream")


def _task_input(*, locale: str = "ru-RU") -> FormatterInput:
    packet = ContextPacket(
        task_id="t-mark",
        user_text="ask",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="r",
        ),
        context_summary="s",
        uncertainty_disposition="default_with_mark",
    )
    return FormatterInput(
        task_id="t-mark",
        context_packet=packet,
        worker_summary="тело ответа",
        response_locale=locale,
        uncertainty_disposition="default_with_mark",
    )


def _agent_input() -> AgentInput:
    return AgentInput(task_id=UUID(int=2), trace_id="t-mark", instruction="format", context={})


def _drain(bridge: TurnSseBridge) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    return events


@pytest.mark.asyncio()
async def test_the_notice_block_is_the_first_frame_before_the_llm_stream() -> None:
    order: list[str] = []
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    agent = FormatterAgent(_OrderHarness(order), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]

    with turn_sse_bridge(bridge):
        output = await agent._run_schema_first_streaming(_agent_input(), _task_input())

    events = _drain(bridge)
    assert events[0]["event"] == "block_delta"
    assert events[0]["index"] == 0
    assert events[0]["block"]["body"] == TrustNotices.line("ru-RU", ASSUMPTION_BASED_ON_KEY)
    assert "llm_stream_start" in order

    # The body was painted at the boundary index (notice occupies 0), not at the model's 0.
    body_indexes = [event["index"] for event in events if event["event"] == "block_delta" and event["index"] > 0]
    assert 1 in body_indexes
    assert output.output is not None
    assert output.output.blocks[0].body == TrustNotices.line("ru-RU", ASSUMPTION_BASED_ON_KEY)  # type: ignore[union-attr]
    assert output.output.blocks[1] == ParagraphBlock(text="тело ответа")


@pytest.mark.asyncio()
async def test_the_result_repeats_the_notice_at_the_same_index() -> None:
    order: list[str] = []
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    agent = FormatterAgent(_OrderHarness(order), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]

    with turn_sse_bridge(bridge):
        output = await agent._run_schema_first_streaming(_agent_input(), _task_input())

    events = _drain(bridge)
    notice_frames = [event for event in events if event["event"] == "block_delta" and event["index"] == 0]
    assert notice_frames, "the notice frame must be painted"
    assert output.output is not None
    final_notice = output.output.blocks[0].model_dump(mode="json")
    assert all(frame["block"] == final_notice for frame in notice_frames), "preview and result disagree"


@pytest.mark.asyncio()
async def test_a_stream_failure_after_the_first_frame_keeps_the_notice_single() -> None:
    order: list[str] = []
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    agent = FormatterAgent(_FailingHarness(order), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]

    with turn_sse_bridge(bridge):
        await agent._run_schema_first_streaming(_agent_input(), _task_input())

    events = _drain(bridge)
    notices = [event for event in events if event["event"] == "block_delta" and event["index"] == 0]
    assert len(notices) == 1, "the failure path must not add a second notice"
    assert notices[0]["block"]["body"] == TrustNotices.line("ru-RU", ASSUMPTION_BASED_ON_KEY)


@pytest.mark.asyncio()
async def test_a_legacy_contract_paints_the_notice_as_prose_not_a_block() -> None:
    """``ChatShell.onBlockDelta`` drops the markdown preview; a lone block would blank it."""
    bridge = TurnSseBridge(stream_contract="legacy_markdown")
    task_input = _task_input()

    with turn_sse_bridge(bridge):
        painted = formatter_agent._paint_turn_notices_before_stream(task_input)

    events = _drain(bridge)
    assert painted == 0, "legacy turns have no typed index space"
    assert not any(event["event"] == "block_delta" for event in events)
    assert events[0]["event"] == "text_delta"
    assert TrustNotices.line("ru-RU", ASSUMPTION_BASED_ON_KEY) in "".join(
        str(event.get("delta", "")) for event in events if event["event"] == "answer_delta"
    )
    assert bridge.has_emitted_answer is False, "the first model chunk must not replace the notice"
    assert bridge.sse_ttft_recorded is True


def test_an_unknown_locale_paints_no_block_and_records_the_measurement() -> None:
    """Fail closed on the *claim*: no copy is a gap, not permission to borrow a script."""
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    task_input = _task_input(locale="ja-JP")

    with turn_sse_bridge(bridge):
        painted = formatter_agent._paint_turn_notices_before_stream(task_input)

    assert painted == 0
    assert _drain(bridge) == []


@pytest.mark.asyncio()
async def test_missing_notice_copy_does_not_shift_the_model_indexes() -> None:
    """Seam 2: the offset is what the renderer actually painted, not a constant.

    With no catalog copy the notice tuple is empty, so ``index_offset == 0`` and the
    model's ``blocks[0]`` is the document's ``blocks[0]`` — the preview frame, the final
    ``result`` and every quote anchor keep the coordinates the client already has (040).
    """
    order: list[str] = []
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    agent = FormatterAgent(
        _OrderHarness(order, locale="ja-JP"),  # type: ignore[arg-type]
        FORMATTER_CONFIG,
        mode="schema_first",
    )

    with turn_sse_bridge(bridge):
        output = await agent._run_schema_first_streaming(_agent_input(), _task_input(locale="ja-JP"))

    events = _drain(bridge)
    body_frames = [event for event in events if event["event"] == "block_delta"]
    assert body_frames, "the answer body must still paint"
    assert body_frames[0]["index"] == 0, "no notice means no offset"
    assert output.output is not None
    assert output.output.blocks == (ParagraphBlock(text="тело ответа"),), "the document has no notice"
    assert output.output.actions == (), "action coordinates must not shift either"


@pytest.mark.asyncio()
async def test_the_first_frame_carries_the_basis_on_the_same_notice() -> None:
    """ADR 0023: the reason is a closed code mapped to catalog copy, painted with the guarantee."""
    order: list[str] = []
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    agent = FormatterAgent(_OrderHarness(order), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]
    task_input = _task_input().model_copy(update={"assumption_basis": "optional_retrieval_empty"})
    expected = TrustNotices.lines(
        "ru-RU",
        unverified=False,
        assumed=True,
        basis="optional_retrieval_empty",
    )[0]

    with turn_sse_bridge(bridge):
        output = await agent._run_schema_first_streaming(_agent_input(), task_input)

    events = _drain(bridge)
    assert events[0]["event"] == "block_delta"
    assert events[0]["index"] == 0
    assert events[0]["block"]["body"] == expected
    assert output.output is not None
    assert output.output.blocks[0].body == expected  # type: ignore[union-attr]


@pytest.mark.asyncio()
async def test_the_legacy_carrier_paints_the_same_catalog_body_not_model_prose() -> None:
    """Seam 4: the deprecated markdown carrier reads the same key, never the draft text."""
    bridge = TurnSseBridge(stream_contract="legacy_markdown")
    task_input = _task_input().model_copy(
        update={
            "worker_summary": "черновик воркера без всяких оговорок",
            "assumption_basis": "optional_retrieval_empty",
        }
    )
    expected = TrustNotices.lines(
        "ru-RU",
        unverified=False,
        assumed=True,
        basis="optional_retrieval_empty",
    )[0]

    with turn_sse_bridge(bridge):
        painted = formatter_agent._paint_turn_notices_before_stream(task_input)

    events = _drain(bridge)
    prose = "".join(str(event.get("delta", "")) for event in events if event["event"] == "answer_delta")
    assert painted == 0
    assert expected in prose
    assert "черновик воркера" not in prose, "the model channel must not author the notice"
