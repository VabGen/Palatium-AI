"""F16 / C23: one Formatter turn has an absolute deadline and a call ledger.

Before the fix the nested budgets (3 parse attempts × 3 schema repairs × 2 locale
repairs × harness retries) were bounded only by the hop budget, and "how many LLM calls
did this turn cost?" could not be answered without reading logs.

Mutation check: with ``turn_expired`` stubbed to ``False`` the three skip tests below
fail because the second call happens and ``deadline_hit`` stays ``False``.
"""

from __future__ import annotations

from time import perf_counter
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.formatter.llm_stream import dispatch
from palatium_ai.application.agents.formatter.repair import (
    generate_document,
    maybe_repair_locale_gated,
)
from palatium_ai.application.agents.formatter.turn_budget import (
    FormatterTurnBudget,
    begin_turn,
    count_llm_call,
    current_turn,
    end_turn,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.messages import AgentInput
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan

if TYPE_CHECKING:
    from pydantic import BaseModel

    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.llm.models import LLMResponseFormat


class _StubHarness:
    """Minimal HarnessPort: returns the scripted completion and counts the calls."""

    def __init__(self, content: str = "Done.") -> None:
        self.calls: list[dict[str, object]] = []
        self._content = content

    async def call_llm(
        self,
        config: AgentConfig,
        messages: list[object],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        max_tokens: int | None = None,
        verbosity: object = None,
    ) -> LLMCompletion:
        _ = config, messages, max_tokens, verbosity
        self.calls.append({"response_format": response_format, "response_model": response_model})
        return LLMCompletion(content=self._content, model="test", finish_reason="stop")

    async def call_llm_stream(
        self,
        config: AgentConfig,
        messages: list[object],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        on_delta: object = None,
        max_tokens: int | None = None,
        verbosity: object = None,
    ) -> LLMCompletion:
        _ = on_delta
        return await self.call_llm(
            config,
            messages,
            response_format=response_format,
            response_model=response_model,
            max_tokens=max_tokens,
            verbosity=verbosity,
        )


def _task(*, response_locale: str = "en-US") -> FormatterInput:
    return FormatterInput(
        task_id="t-turn-budget",
        context_packet=ContextPacket(
            task_id="t-turn-budget",
            user_text="hi",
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
        ),
        worker_summary="Done.",
        response_locale=response_locale,
    )


def test_a_fresh_turn_has_time_left() -> None:
    budget = FormatterTurnBudget(deadline_seconds=60.0, started_at=perf_counter())

    assert not budget.expired()
    assert 59.0 < budget.remaining_seconds() <= 60.0


def test_remaining_never_goes_negative() -> None:
    """The ledger reports 0, not a negative remainder, once the budget is spent."""
    budget = FormatterTurnBudget(deadline_seconds=0.001, started_at=perf_counter() - 10.0)

    assert budget.expired()
    assert budget.remaining_seconds() == 0.0


def test_calls_are_charged_only_inside_a_turn() -> None:
    """A stray helper call outside a turn must not invent a ledger."""
    budget, token = begin_turn(deadline_seconds=60.0)
    try:
        assert current_turn() is budget
        count_llm_call()
        count_llm_call()
    finally:
        end_turn(token)

    assert budget.llm_calls == 2
    assert current_turn() is None
    count_llm_call()
    assert budget.llm_calls == 2


@pytest.mark.asyncio()
async def test_dispatch_charges_the_active_turn() -> None:
    harness = _StubHarness()
    budget, token = begin_turn(deadline_seconds=60.0)
    try:
        await dispatch(
            harness=harness,  # type: ignore[arg-type]
            config=FORMATTER_CONFIG,
            messages=[ChatMessage(role="user", content="hi")],
            max_tokens=128,
            on_delta=None,
        )
    finally:
        end_turn(token)

    assert budget.llm_calls == 1
    assert len(harness.calls) == 1


@pytest.mark.asyncio()
async def test_schema_repair_is_skipped_when_the_turn_deadline_is_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second (repair) call is what the ceiling buys back."""
    monkeypatch.setattr(
        "palatium_ai.application.agents.formatter.repair.markdown_to_content_document",
        lambda _markdown, _task: (_ for _ in ()).throw(ValueError("boom")),
    )
    before = agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "turn_deadline_skip_schema_repair")
    harness = _StubHarness()
    budget, token = begin_turn(deadline_seconds=0.0)
    try:
        with pytest.raises(ValueError, match="boom"):
            await generate_document(
                harness=harness,  # type: ignore[arg-type]
                config=FORMATTER_CONFIG,
                messages=[ChatMessage(role="user", content="hi")],
                task_input=_task(),
                max_tokens=1_024,
                agent_role=FORMATTER_CONFIG.role,
            )
    finally:
        end_turn(token)

    assert len(harness.calls) == 1
    assert budget.llm_calls == 1
    assert budget.deadline_hit
    assert (
        agent_metrics.node_execution_count(
            FORMATTER_CONFIG.role,
            "turn_deadline_skip_schema_repair",
        )
        == before + 1
    )


@pytest.mark.asyncio()
async def test_locale_repair_is_skipped_when_the_turn_deadline_is_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document

    task = _task(response_locale="ru-RU")
    document = markdown_to_content_document("Hello, this is an English answer.", task)
    before = agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "turn_deadline_skip_locale_repair")
    harness = _StubHarness()
    budget, token = begin_turn(deadline_seconds=0.0)
    try:
        repaired = await maybe_repair_locale_gated(
            harness=harness,  # type: ignore[arg-type]
            config=FORMATTER_CONFIG,
            messages=[ChatMessage(role="user", content="hi")],
            document=document,
            task_input=task,
            max_tokens=1_024,
            agent_role=FORMATTER_CONFIG.role,
        )
    finally:
        end_turn(token)

    assert repaired is document
    assert harness.calls == []
    assert budget.deadline_hit
    assert (
        agent_metrics.node_execution_count(
            FORMATTER_CONFIG.role,
            "turn_deadline_skip_locale_repair",
        )
        == before + 1
    )


def test_a_turn_that_fits_is_not_a_deadline_hit() -> None:
    """Ending after the deadline is not a hit — only dropping a repair is."""
    budget, token = begin_turn(deadline_seconds=0.0)
    try:
        # No gate ran, so nothing marked the turn.
        assert budget.expired()
        assert not budget.deadline_hit
    finally:
        end_turn(token)


def test_turn_metric_records_the_call_count_and_the_hit() -> None:
    turns_before = len(agent_metrics.formatter_turn_llm_calls())
    hits_before = agent_metrics.formatter_turn_deadline_hit_count()

    agent_metrics.record_formatter_turn(llm_calls=4, deadline_hit=True)

    assert agent_metrics.formatter_turn_llm_calls()[turns_before:] == (4,)
    assert agent_metrics.formatter_turn_deadline_hit_count() == hits_before + 1


@pytest.mark.asyncio()
async def test_run_records_the_turn_and_closes_it() -> None:
    """``run`` must close the ledger on both exit paths — a leaked turn would charge
    the next request's calls to this one.
    """
    from palatium_ai.application.agents.formatter.agent import FormatterAgent

    document: ContentDocument = _document()
    harness = _StubHarness(content=document.model_dump_json())
    agent = FormatterAgent(harness, FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]
    before = len(agent_metrics.formatter_turn_llm_calls())

    await agent.run(_agent_input())

    assert current_turn() is None
    assert agent_metrics.formatter_turn_llm_calls()[before:] == (1,)


def _document() -> ContentDocument:
    from palatium_ai.domain.content import CalloutBlock, ContentDocument, DocumentMeta

    return ContentDocument(
        locale="en-US",
        title=None,
        blocks=(CalloutBlock(tone="success", title="Done", body="No errors."),),
        meta=DocumentMeta(confidence=0.9),
    )


def _agent_input() -> AgentInput:
    packet = ContextPacket(
        task_id="t1",
        user_text="hi",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
    )
    return AgentInput(
        task_id=UUID(int=1),
        trace_id="t",
        instruction="format",
        context={"context_packet_json": packet.model_dump_json(), "worker_summary": "Done."},
    )
