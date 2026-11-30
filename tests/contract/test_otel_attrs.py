# tests/contract/test_otel_attrs.py

"""SPEC-006 §5/§7/§8: дерево спанов хода и обязательные GenAI-атрибуты.

Контракт ровно тот, что в §5: ``palatium.turn`` → ``chat`` → ``execute_tool``. Проверяется
не факт «спан создан», а что на каждом уровне лежит факт, без которого диагностика хода
невозможна: модель, провайдер, usage, finish_reason, RBAC-решение. Содержимое сообщений —
отдельный контракт: его нет по умолчанию, а при ``OTEL_CAPTURE_CONTENT=true`` оно обязано
быть отредактировано (020), иначе флаг стал бы дырой, а не диагностикой.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.tools.executor import ToolExecutor, ToolRbacDenied
from palatium_ai.core.observability import gen_ai
from palatium_ai.core.observability.gen_ai import (
    ATTR_AGENT_ROLE,
    ATTR_CONVERSATION_ID,
    ATTR_DURATION_MS,
    ATTR_FINISH_REASONS,
    ATTR_INPUT_MESSAGES,
    ATTR_INPUT_TOKENS,
    ATTR_MCP_SERVER,
    ATTR_OUTPUT_MESSAGES,
    ATTR_OUTPUT_TOKENS,
    ATTR_POLICY_VERSION,
    ATTR_PROMPT_VERSION,
    ATTR_PROVIDER_NAME,
    ATTR_RBAC_DECISION,
    ATTR_REQUEST_MODEL,
    ATTR_TEMPERATURE,
    ATTR_TOOL_NAME,
    ATTR_TURN_ID,
    CHAT_SPAN_NAME,
    TOOL_SPAN_NAME,
    TURN_SPAN_NAME,
    chat_span,
    configure_gen_ai,
    tool_span,
    turn_span,
)
from palatium_ai.core.observability.otel import derive_metrics_endpoint
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)


@pytest.fixture(autouse=True)
def _reset_content_gate() -> Iterator[None]:
    """The capture flag is process state; one leaking test would hide PII in prod."""
    configure_gen_ai(capture_content=False)
    yield
    configure_gen_ai(capture_content=False)


@pytest.fixture()
def exporter(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    """In-memory exporter wired into ``gen_ai.get_tracer`` (no global provider set)."""
    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    tracer = provider.get_tracer("otel-attrs-test")
    monkeypatch.setattr(gen_ai, "get_tracer", lambda: tracer)
    return sink


class _UsageLLM:
    """LLMPort double that reports usage, so the chat span has facts to carry."""

    def __init__(self, model: str) -> None:
        self._model = model

    @property
    def resolved_model(self) -> str:
        return self._model

    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMCompletion:
        del messages, kwargs
        return LLMCompletion(
            content="ok",
            model=self._model,
            usage=LLMUsage(prompt_tokens=11, completion_tokens=5, total_tokens=16),
            finish_reason="stop",
        )


async def _unused_handler(params: ChatMessage) -> str:
    del params
    return "unused"


def _spans_by_name(exporter: InMemorySpanExporter) -> dict[str, ReadableSpan]:
    return {span.name: span for span in exporter.get_finished_spans()}


def test_turn_chat_tool_tree_carries_required_attributes(exporter: InMemorySpanExporter) -> None:
    with (
        turn_span(conversation_id="thread-1", turn_id="turn-1", policy_version="policies-v1"),
        chat_span(
            model="openai/tier-mid",
            provider="openai",
            agent_role="researcher",
            prompt_version="sha16-abc",
            temperature=0.2,
        ) as chat,
    ):
        with tool_span(tool_name="search_knowledge", mcp_server="platform", rbac_decision="allow") as tool:
            tool.record_duration(seconds=0.25)
        chat.record_usage(prompt_tokens=10, completion_tokens=4, finish_reason="stop")

    spans = _spans_by_name(exporter)
    turn = spans[TURN_SPAN_NAME]
    chat_span_obj = spans[CHAT_SPAN_NAME]
    tool_span_obj = spans[TOOL_SPAN_NAME]

    assert turn.attributes[ATTR_CONVERSATION_ID] == "thread-1"
    assert turn.attributes[ATTR_TURN_ID] == "turn-1"
    assert turn.attributes[ATTR_POLICY_VERSION] == "policies-v1"

    chat_attrs = chat_span_obj.attributes
    assert chat_attrs[ATTR_REQUEST_MODEL] == "openai/tier-mid"
    assert chat_attrs[ATTR_PROVIDER_NAME] == "openai"
    assert chat_attrs[ATTR_AGENT_ROLE] == "researcher"
    assert chat_attrs[ATTR_PROMPT_VERSION] == "sha16-abc"
    assert chat_attrs[ATTR_TEMPERATURE] == 0.2
    assert chat_attrs[ATTR_INPUT_TOKENS] == 10
    assert chat_attrs[ATTR_OUTPUT_TOKENS] == 4
    assert list(chat_attrs[ATTR_FINISH_REASONS]) == ["stop"]

    tool_attrs = tool_span_obj.attributes
    assert tool_attrs[ATTR_TOOL_NAME] == "search_knowledge"
    assert tool_attrs[ATTR_MCP_SERVER] == "platform"
    assert tool_attrs[ATTR_RBAC_DECISION] == "allow"
    assert float(tool_attrs[ATTR_DURATION_MS]) >= 0.0

    # Hierarchy: chat hangs off the turn, tool hangs off the chat (SPEC-006 §5 tree).
    turn_ctx = turn.get_span_context()
    chat_ctx = chat_span_obj.get_span_context()
    assert chat_span_obj.parent is not None
    assert chat_span_obj.parent.span_id == turn_ctx.span_id
    assert tool_span_obj.parent is not None
    assert tool_span_obj.parent.span_id == chat_ctx.span_id


def test_content_is_not_captured_without_the_flag(exporter: InMemorySpanExporter) -> None:
    """Gherkin §7 «Секреты не утекают в спаны»: default has no message bodies."""
    assert gen_ai.content_capture_enabled() is False
    with chat_span(
        model="openai/tier-mid",
        provider="openai",
        agent_role="researcher",
        prompt_version="v1",
        temperature=None,
    ) as chat:
        chat.record_content(
            request_messages=[{"role": "user", "content": "пароль: hunter2"}],
            response_text="готово",
        )

    attrs = _spans_by_name(exporter)[CHAT_SPAN_NAME].attributes
    assert ATTR_INPUT_MESSAGES not in attrs
    assert ATTR_OUTPUT_MESSAGES not in attrs


def test_captured_content_is_redacted_and_truncated(exporter: InMemorySpanExporter) -> None:
    """Capture is opt-in *and* redacted: the flag lifts the ban on content, not on PII."""
    configure_gen_ai(capture_content=True)
    with chat_span(
        model="openai/tier-mid",
        provider="openai",
        agent_role="researcher",
        prompt_version="v1",
        temperature=None,
    ) as chat:
        chat.record_content(
            request_messages=[{"role": "user", "content": "напиши ivan.petrov@example.com"}],
            response_text="x" * 25_000,
        )

    attrs = _spans_by_name(exporter)[CHAT_SPAN_NAME].attributes
    captured = str(attrs[ATTR_INPUT_MESSAGES])
    assert "ivan.petrov@example.com" not in captured
    assert "<email>" in captured
    assert len(str(attrs[ATTR_OUTPUT_MESSAGES])) <= 20_000


@pytest.mark.parametrize(
    "model,expected",
    (
        ("openai/tier-mid", "openai"),
        ("anthropic/claude-opus", "anthropic"),
        ("tier-small", "unknown"),
        ("", "unknown"),
    ),
)
def test_provider_name_comes_from_the_transport_prefix(model: str, expected: str) -> None:
    assert gen_ai.provider_name_from_model(model) == expected


@pytest.mark.parametrize(
    "traces_endpoint,expected",
    (
        ("http://otel:4318/v1/traces", "http://otel:4318/v1/metrics"),
        ("http://otel:4318/v1/traces/", "http://otel:4318/v1/metrics"),
        ("http://otel:4318", None),
        ("", None),
    ),
)
def test_metrics_endpoint_is_derived_from_the_traces_endpoint(
    traces_endpoint: str,
    expected: str | None,
) -> None:
    assert derive_metrics_endpoint(traces_endpoint) == expected


def test_spans_are_noops_without_a_tracer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tracing disabled must not change behaviour — callers never guard each call."""
    monkeypatch.setattr(gen_ai, "get_tracer", lambda: None)
    with (
        turn_span(conversation_id="thread-1", turn_id="turn-1", policy_version="v1"),
        chat_span(
            model="openai/tier-mid",
            provider="openai",
            agent_role="researcher",
            prompt_version="v1",
            temperature=None,
        ) as chat,
        tool_span(tool_name="search", mcp_server="platform", rbac_decision="allow") as tool,
    ):
        chat.record_usage(prompt_tokens=1, completion_tokens=1, finish_reason="stop")
        chat.record_content(request_messages=[{"role": "user", "content": "hi"}], response_text="ok")
        tool.record_duration(seconds=0.01)


@pytest.mark.asyncio()
async def test_harness_emits_exactly_one_chat_span_per_call(exporter: InMemorySpanExporter) -> None:
    """The span lives on the call site (040): model and usage are the ones actually used."""
    harness = Harness(llm=_UsageLLM("openai/tier-mid"))
    config = AgentConfig(name="t", role="researcher", model_tier="mid")

    await harness.call_llm(config, [ChatMessage(role="user", content="hi")])

    chats = [span for span in exporter.get_finished_spans() if span.name == CHAT_SPAN_NAME]
    assert len(chats) == 1
    attrs = chats[0].attributes
    assert attrs[ATTR_REQUEST_MODEL] == "openai/tier-mid"
    assert attrs[ATTR_PROVIDER_NAME] == "openai"
    assert attrs[ATTR_INPUT_TOKENS] == 11
    assert attrs[ATTR_OUTPUT_TOKENS] == 5
    assert list(attrs[ATTR_FINISH_REASONS]) == ["stop"]
    assert attrs[ATTR_PROMPT_VERSION] != "unknown"


@pytest.mark.asyncio()
async def test_denied_tool_call_is_visible_as_a_span(
    exporter: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
    sample_agent_config: AgentConfig,
) -> None:
    """A refusal is a tool call that did not happen — the trace must still show it."""

    class _Audit:
        async def append_async(self, **kwargs: object) -> None:
            del kwargs

    monkeypatch.setattr("palatium_ai.application.tools.executor.get_audit_logger", lambda: _Audit())
    executor = ToolExecutor(sample_agent_config)

    outcome = await executor.try_execute(
        "send_email",
        ChatMessage(role="user", content="x"),
        _unused_handler,
        context=AgentContext(thread_id="thread-deny"),
    )

    assert isinstance(outcome, ToolRbacDenied)
    tool = _spans_by_name(exporter)[TOOL_SPAN_NAME]
    assert tool.attributes[ATTR_TOOL_NAME] == "send_email"
    assert tool.attributes[ATTR_RBAC_DECISION] == "deny"
