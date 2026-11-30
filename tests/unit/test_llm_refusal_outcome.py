"""``finish_reason`` refuses separately from ``max_tokens``; a refusal never enters repair (C25).

Anthropic's structured-output contract names two checks *before* parsing: a policy refusal
(``stop_reason="refusal"``) and a token-ceiling stop. Only the second is a size problem
that a wider budget can fix. Before this module existed, a refusal was an untyped
"no JSON here": it raised ``ValidationError`` inside the schema-first attempt, was filed as
``invalid`` and bought a second, equally-refused call — the same defect (a paid round for
nothing) that ADR-0015 closed for ``length``.

The tests pin four layers, from the axis down to the document the user sees:

* ``completion_outcome`` — one closed classification, provider spellings collapsed;
* ``is_transient_llm_error`` — a refusal is not retried (no second paid call);
* the harness — raises a typed ``LLMRefusalError`` *before* any parse, accounts the cost
  first, and logs ``outcome=refusal`` / ``refused=true``;
* the formatter — a refused attempt and a refused repair both end deterministically, and
  the refusal prose is never published as the answer.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from palatium_ai.application.agents import harness as harness_module
from palatium_ai.application.agents.formatter.agent import FormatterAgent
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.harness import Harness
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.messages import AgentInput
from palatium_ai.domain.content import CalloutBlock, ContentDocument, DocumentMeta
from palatium_ai.domain.llm.errors import EmptyLLMCompletionError, LLMRefusalError
from palatium_ai.domain.llm.models import (
    ChatMessage,
    LLMCompletion,
    LLMResponseFormat,
    LLMStreamDelta,
    LLMUsage,
    completion_outcome,
)
from palatium_ai.domain.policies.llm_retry import is_transient_llm_error

if TYPE_CHECKING:
    from pydantic import BaseModel


# --- 1. the axis: one owner, provider spellings collapsed ------------------------


@pytest.mark.parametrize("reason", ("length", "max_tokens", "max_output_tokens", " MAX_TOKENS "))
def test_a_length_stop_is_incomplete(reason: str) -> None:
    assert completion_outcome(reason) == "incomplete"


@pytest.mark.parametrize(
    "reason",
    (
        "refusal",
        "content_filter",
        "SAFETY",
        "IMAGE_SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
    ),
)
def test_a_policy_decline_is_a_refusal_not_an_incomplete_answer(reason: str) -> None:
    """Mutation: fold ``refusal`` back into ``complete`` and every case here turns red."""
    assert completion_outcome(reason) == "refusal"
    assert completion_outcome(reason) != "incomplete", "a refusal is not a size problem"


@pytest.mark.parametrize("reason", (None, "", "stop", "end_turn", "tool_use", "whatever"))
def test_every_other_stop_stays_complete(reason: str | None) -> None:
    assert completion_outcome(reason) == "complete"


# --- 2. retry class: a refusal is never retried ----------------------------------


def test_a_refusal_is_not_retried() -> None:
    assert is_transient_llm_error(LLMRefusalError(finish_reason="refusal", model="tier-mid")) is False


def test_an_empty_body_that_stopped_on_a_refusal_is_not_retried() -> None:
    """An empty refusal must not be read as a transient empty completion (a retry pays twice)."""
    assert is_transient_llm_error(EmptyLLMCompletionError(finish_reason="refusal")) is False
    assert is_transient_llm_error(EmptyLLMCompletionError(finish_reason="content_filter")) is False
    assert is_transient_llm_error(EmptyLLMCompletionError(finish_reason="stop")) is True
    assert is_transient_llm_error(TimeoutError()) is True


# --- shared doubles --------------------------------------------------------------


class _LogSpy:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def debug(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def info(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def error(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def outcome(self) -> dict[str, Any]:
        matches = [fields for event, fields in self.events if event == "harness.llm_result"]
        assert len(matches) == 1, f"one completed call is exactly one outcome line, got {self.events}"
        return matches[0]


class _ScriptedLLM:
    """LLMPort double: every ``generate``/``generate_stream`` pops the next scripted item.

    Both entry points share one queue on purpose: the schema-first streaming attempt and
    the one-shot repair are two calls of the same agent, and "the refusal happened on the
    second call" is exactly the case that used to be reported as ``repair_failed``.
    """

    def __init__(self, responses: list[LLMCompletion]) -> None:
        self._responses = list(responses)
        self.calls = 0

    @property
    def resolved_model(self) -> str:
        return "tier-small"

    def _next(self) -> LLMCompletion:
        self.calls += 1
        return self._responses.pop(0)

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, model, temperature, max_tokens, response_format, response_model, timeout_seconds, _controls
        return self._next()

    def generate_stream(self, *args: object, **kwargs: object) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs
        completion = self._next()

        async def _iterate() -> AsyncIterator[LLMStreamDelta]:
            if completion.content:
                yield LLMStreamDelta(content=completion.content)
            yield LLMStreamDelta(finish_reason=completion.finish_reason, usage=completion.usage)

        return _iterate()


def _refusal(content: str = "I'm sorry, but I can't help with that request.") -> LLMCompletion:
    return LLMCompletion(
        content=content,
        model="tier-small",
        usage=LLMUsage(prompt_tokens=120, completion_tokens=12),
        finish_reason="refusal",
    )


def _invalid_json() -> LLMCompletion:
    return LLMCompletion(content='{"blocks": [', model="tier-small", usage=LLMUsage(prompt_tokens=120))


_HARNESS_CONFIG = AgentConfig(
    name="formatter",
    role="formatter",
    model_tier="mid",
    allowed_tools=(),
    confidence_threshold=0.7,
    # Three attempts available on purpose: the assertions below prove the refusal did not
    # consume them.
    max_retries=3,
)


_MESSAGES = [ChatMessage(role="user", content="напиши проект ответа")]


# --- 3. the harness: typed failure before any parse ------------------------------


@pytest.mark.asyncio()
async def test_a_refusal_raises_typed_and_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _LogSpy()
    monkeypatch.setattr(harness_module, "logger", spy)
    llm = _ScriptedLLM([_refusal()])
    before = agent_metrics.error_count("formatter", "llm_refusal")

    with pytest.raises(LLMRefusalError) as caught:
        await Harness(llm=llm).call_llm(_HARNESS_CONFIG, _MESSAGES, response_format="text")

    assert caught.value.finish_reason == "refusal"
    assert llm.calls == 1, "a refusal is the same answer to the same prompt: no retry"
    outcome = spy.outcome()
    assert outcome["outcome"] == "refusal"
    assert outcome["refused"] is True
    assert outcome["truncated"] is False
    assert outcome["finish_reason"] == "refusal"
    assert agent_metrics.error_count("formatter", "llm_refusal") == before + 1


@pytest.mark.asyncio()
async def test_a_streamed_refusal_is_typed_and_the_body_is_not_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _LogSpy()
    monkeypatch.setattr(harness_module, "logger", spy)
    llm = _ScriptedLLM([_refusal()])

    with pytest.raises(LLMRefusalError):
        await Harness(llm=llm).call_llm_stream(_HARNESS_CONFIG, _MESSAGES, response_format="text")

    assert llm.calls == 1
    assert spy.outcome()["refused"] is True


@pytest.mark.asyncio()
async def test_an_empty_refusal_is_not_reported_as_an_empty_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ordering pin: the refusal check sits before the empty-body guard."""
    monkeypatch.setattr(harness_module, "logger", _LogSpy())
    empty_refusal = LLMCompletion(content="", model="tier-small", finish_reason="content_filter")
    llm = _ScriptedLLM([empty_refusal])

    with pytest.raises(LLMRefusalError):
        await Harness(llm=llm).call_llm(_HARNESS_CONFIG, _MESSAGES)

    assert llm.calls == 1


# --- 4. the formatter: a refusal ends deterministically, never as repair ---------


def _context_packet_json() -> str:
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.mcp.models import ToolExecutionPlan

    return ContextPacket(
        task_id="t1",
        user_text="hi",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
    ).model_dump_json()


def _agent_input() -> AgentInput:
    return AgentInput(
        task_id=UUID(int=1),
        trace_id="t",
        instruction="format",
        context={"context_packet_json": _context_packet_json(), "worker_summary": "Готово: проверено 3 пункта."},
    )


def _document_json() -> str:
    document = ContentDocument(
        locale="en-US",
        title="Status",
        blocks=(CalloutBlock(tone="success", title="Done", body="No errors.", icon="success"),),
        meta=DocumentMeta(confidence=0.9),
    )
    return document.model_dump_json()


@pytest.mark.asyncio()
async def test_a_refused_schema_attempt_is_not_repaired_and_never_publishes_the_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole point of C25: one paid call, a deterministic answer, no refusal prose.

    Mutation: drop ``except LLMRefusalError`` from ``_run_schema_first_streaming`` — the
    attempt falls into the generic handler, the ``outcome="refusal"`` counter stays at
    zero and the operator loses the distinction between "model declined" and "transport
    broke".
    """
    monkeypatch.setattr(harness_module, "logger", _LogSpy())
    llm = _ScriptedLLM([_refusal("I cannot produce that document for you.")])
    agent = FormatterAgent(Harness(llm=llm), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]
    refusals_before = agent_metrics.formatter_schema_count("schema_first", "refusal")
    invalid_before = agent_metrics.formatter_schema_count("schema_first", "invalid")

    output = await agent.run(_agent_input())

    assert isinstance(output.output, ContentDocument)
    assert llm.calls == 1, "a refusal must not buy a repair round"
    assert output.status == "partial", "a deterministic draft must not pass as a clean LLM success"
    rendered = output.output.plain_text()
    assert "cannot produce" not in rendered.lower(), "the refusal body is model prose, not the answer"
    assert "Готово" in rendered, "the worker draft is what the turn actually owns"
    assert agent_metrics.formatter_schema_count("schema_first", "refusal") == refusals_before + 1
    assert agent_metrics.formatter_schema_count("schema_first", "invalid") == invalid_before


@pytest.mark.asyncio()
async def test_a_refused_repair_is_a_named_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Attempt 1 is malformed, the repair is refused: two calls, ``repair_refused``, stop."""
    monkeypatch.setattr(harness_module, "logger", _LogSpy())
    llm = _ScriptedLLM([_invalid_json(), _refusal()])
    agent = FormatterAgent(Harness(llm=llm), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]
    refused_before = agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "schema_repair:refused")
    failed_before = agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "schema_repair:failed")

    output = await agent.run(_agent_input())

    assert isinstance(output.output, ContentDocument)
    assert llm.calls == 2, "the repair happens once and the refusal ends the loop"
    assert agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "schema_repair:refused") == refused_before + 1
    assert agent_metrics.node_execution_count(FORMATTER_CONFIG.role, "schema_repair:failed") == failed_before
    assert "Готово" in output.output.plain_text()


@pytest.mark.asyncio()
async def test_a_refused_markdown_attempt_is_not_published_as_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy path: refusal prose would parse as a *valid* Markdown answer — it must not."""
    monkeypatch.setattr(harness_module, "logger", _LogSpy())
    llm = _ScriptedLLM([_refusal("I cannot answer that.")])
    agent = FormatterAgent(Harness(llm=llm), FORMATTER_CONFIG, mode="legacy")  # type: ignore[arg-type]
    refusals_before = agent_metrics.formatter_schema_count("legacy_markdown", "refusal")

    output = await agent.run(_agent_input())

    assert isinstance(output.output, ContentDocument)
    assert llm.calls == 1
    assert agent_metrics.formatter_schema_count("legacy_markdown", "refusal") == refusals_before + 1
    rendered = output.output.plain_text()
    assert "cannot answer" not in rendered.lower()
    assert "Готово" in rendered


@pytest.mark.asyncio()
async def test_a_normal_completion_still_reaches_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: the guard is a refusal branch, not a blanket block on the schema path."""
    monkeypatch.setattr(harness_module, "logger", _LogSpy())
    llm = _ScriptedLLM([LLMCompletion(content=_document_json(), model="tier-small", finish_reason="stop")])
    agent = FormatterAgent(Harness(llm=llm), FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]

    output = await agent.run(_agent_input())

    assert isinstance(output.output, ContentDocument)
    assert output.output.title == "Status"
    assert llm.calls == 1
