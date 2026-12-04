# src/palatium_ai/core/observability/gen_ai.py

"""OTel GenAI-спаны хода: `palatium.turn` → `chat` → `execute_tool` (SPEC-006 §5).

Зачем отдельный модуль, а не ещё один декоратор. `traceable` умеет только имя спана:
у `chat` атрибуты появляются **в процессе** вызова (usage и finish_reason известны лишь
после ответа), а у `execute_tool` — после RBAC-решения. Записывать их «потом» по трейсу
запрещено 040 («никогда потом»), поэтому здесь контекстные менеджеры, которые держат спан
открытым и заполняют его на месте.

Что здесь **не** делается:

* нет собственных имён метрик — `gen_ai.client.*` создаются из OTel meter, а
  Prometheus-серии (`palatium_agent_*`) остаются владельцем дашбордов (040, 050);
* нет текста сообщений по умолчанию: `gen_ai.input.messages`/`gen_ai.output.messages`
  пишутся только при `OTEL_CAPTURE_CONTENT=true` и только после `redact_text` +
  `scrub_pii(profile="observability")` (020). Секреты и PII не попадают в спаны даже
  при включённом флаге — флаг снимает запрет на *содержимое*, а не на редакцию;
* нет второго слоя трассировки: спаны создаются тем же `get_tracer()`, что и `traceable`.
"""

from __future__ import annotations

import json
import time

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import lru_cache
from typing import Final

from palatium_ai.core.logging.redact import redact_text
from palatium_ai.core.observability.otel import get_tracer
from palatium_ai.core.security.pii.scrub import scrub_pii

#: Имена спанов (SPEC-006 §5). Стабильны: по ним строятся запросы в Langfuse.
TURN_SPAN_NAME: Final[str] = "palatium.turn"
CHAT_SPAN_NAME: Final[str] = "chat"
TOOL_SPAN_NAME: Final[str] = "execute_tool"

#: Закрытый набор атрибутов. Имена — из OTel GenAI semconv; собственных не вводим.
ATTR_CONVERSATION_ID: Final[str] = "gen_ai.conversation.id"
ATTR_TURN_ID: Final[str] = "turn_id"
ATTR_POLICY_VERSION: Final[str] = "policy_version"
ATTR_REQUEST_MODEL: Final[str] = "gen_ai.request.model"
ATTR_PROVIDER_NAME: Final[str] = "gen_ai.provider.name"
ATTR_INPUT_TOKENS: Final[str] = "gen_ai.usage.input_tokens"
ATTR_OUTPUT_TOKENS: Final[str] = "gen_ai.usage.output_tokens"
ATTR_FINISH_REASONS: Final[str] = "gen_ai.response.finish_reasons"
ATTR_TEMPERATURE: Final[str] = "gen_ai.request.temperature"
ATTR_PROMPT_VERSION: Final[str] = "prompt_version"
ATTR_AGENT_ROLE: Final[str] = "agent_role"
ATTR_TOOL_NAME: Final[str] = "gen_ai.tool.name"
ATTR_MCP_SERVER: Final[str] = "mcp.server"
ATTR_RBAC_DECISION: Final[str] = "rbac.decision"
ATTR_DURATION_MS: Final[str] = "duration_ms"
ATTR_INPUT_MESSAGES: Final[str] = "gen_ai.input.messages"
ATTR_OUTPUT_MESSAGES: Final[str] = "gen_ai.output.messages"

#: Потолок содержимого одного спана: диагностика, а не архив промптов (065 budget).
_MAX_CAPTURE_CHARS: Final[int] = 20_000

_capture_content = False


def configure_gen_ai(*, capture_content: bool) -> None:
    """Set the content-capture gate at startup (from ``OTEL_CAPTURE_CONTENT``)."""
    global _capture_content
    _capture_content = bool(capture_content)


def content_capture_enabled() -> bool:
    """True when spans may carry (redacted) message content."""
    return _capture_content


def _set_attribute(span: object | None, key: str, value: object) -> None:
    setter = getattr(span, "set_attribute", None)
    if span is None or not callable(setter):
        return
    setter(key, value)


def _set_attributes(span: object | None, attributes: Mapping[str, object]) -> None:
    if span is None:
        return
    for key, value in attributes.items():
        _set_attribute(span, key, value)


@contextmanager
def turn_span(*, conversation_id: str, turn_id: str, policy_version: str) -> Iterator[None]:
    """``invoke_agent``-спан одного хода: без него chat-спаны висят в воздухе."""
    tracer = get_tracer()
    if tracer is None:
        yield
        return
    with tracer.start_as_current_span(TURN_SPAN_NAME) as span:
        _set_attributes(
            span,
            {
                ATTR_CONVERSATION_ID: (conversation_id or "").strip(),
                ATTR_TURN_ID: (turn_id or "").strip(),
                ATTR_POLICY_VERSION: (policy_version or "").strip(),
            },
        )
        yield


def provider_name_from_model(model: str) -> str:
    """``gen_ai.provider.name`` from the transport prefix of a resolved model alias.

    ``openai/gpt-4o`` → ``openai``. A bare alias (``tier-small`` before resolution, or a
    provider that needs no prefix) is honestly ``unknown``: guessing a vendor from a tier
    name would be invention, not observation (040). The prefix is read here instead of
    from the adapter so ``core`` keeps no dependency on ``infrastructure`` (050).
    """
    prefix, sep, _ = (model or "").strip().partition("/")
    return prefix.strip().lower() if sep and prefix.strip() else "unknown"


class ChatSpan:
    """Handle of one ``chat`` span: attributes are filled as facts become known."""

    __slots__ = ("_model", "_provider", "_span", "_started")

    def __init__(self, span: object | None, *, model: str = "", provider: str = "", started: float = 0.0) -> None:
        self._span = span
        self._model = model
        self._provider = provider
        self._started = started

    def record_usage(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        finish_reason: str | None,
    ) -> None:
        """Usage and finish reason exist only after the provider answered."""
        _set_attributes(
            self._span,
            {
                ATTR_INPUT_TOKENS: max(0, int(prompt_tokens)),
                ATTR_OUTPUT_TOKENS: max(0, int(completion_tokens)),
                ATTR_FINISH_REASONS: [finish_reason] if finish_reason else [],
            },
        )
        _record_token_metric("input", prompt_tokens)
        _record_token_metric("output", completion_tokens)

    def record_content(self, *, request_messages: Sequence[Mapping[str, str]], response_text: str) -> None:
        """Content is opt-in, truncated and scrubbed; secrets/PII never pass through."""
        if not content_capture_enabled():
            return
        _set_attribute(self._span, ATTR_INPUT_MESSAGES, _serialize_messages(request_messages))
        _set_attribute(self._span, ATTR_OUTPUT_MESSAGES, _scrub(response_text)[:_MAX_CAPTURE_CHARS])

    def _finish(self) -> None:
        if self._span is None:
            return
        _record_operation_duration(
            operation="chat",
            model=self._model,
            provider=self._provider,
            seconds=time.perf_counter() - self._started,
        )


@contextmanager
def chat_span(
    *,
    model: str,
    provider: str,
    agent_role: str,
    prompt_version: str,
    temperature: float | None,
) -> Iterator[ChatSpan]:
    """One LLM call: ``gen_ai.request.model`` is the resolved alias, not the agent tier."""
    tracer = get_tracer()
    if tracer is None:
        yield ChatSpan(None)
        return
    started = time.perf_counter()
    with tracer.start_as_current_span(CHAT_SPAN_NAME) as span:
        _set_attributes(
            span,
            {
                ATTR_REQUEST_MODEL: (model or "unknown").strip(),
                ATTR_PROVIDER_NAME: (provider or "unknown").strip(),
                ATTR_AGENT_ROLE: (agent_role or "unknown").strip(),
                ATTR_PROMPT_VERSION: (prompt_version or "").strip(),
            },
        )
        if temperature is not None:
            _set_attribute(span, ATTR_TEMPERATURE, float(temperature))
        chat = ChatSpan(span, model=model, provider=provider, started=started)
        try:
            yield chat
        finally:
            chat._finish()


class ToolSpan:
    """Handle of one ``execute_tool`` span."""

    __slots__ = ("_span", "_started", "_tool_name")

    def __init__(self, span: object | None, *, tool_name: str = "", started: float = 0.0) -> None:
        self._span = span
        self._tool_name = tool_name
        self._started = started

    def record_duration(self, *, seconds: float) -> None:
        _set_attribute(self._span, ATTR_DURATION_MS, round(max(0.0, float(seconds)) * 1000.0, 3))

    def _finish(self) -> None:
        if self._span is None:
            return
        self.record_duration(seconds=time.perf_counter() - self._started)
        _record_operation_duration(
            operation="execute_tool",
            model=self._tool_name,
            provider="mcp",
            seconds=time.perf_counter() - self._started,
        )


@contextmanager
def tool_span(*, tool_name: str, mcp_server: str, rbac_decision: str) -> Iterator[ToolSpan]:
    """One tool call: ``rbac.decision`` is the code's verdict, not the model's claim.

    Always records into the turn tool ledger (ADR 0033) even when OTel/Langfuse is down.
    """
    from palatium_ai.core.observability.turn_tool_ledger import record_turn_tool

    status = (rbac_decision or "unknown").strip() or "unknown"
    record_turn_tool(name=tool_name, status=status, mcp_server=mcp_server)
    tracer = get_tracer()
    if tracer is None:
        yield ToolSpan(None)
        return
    started = time.perf_counter()
    with tracer.start_as_current_span(TOOL_SPAN_NAME) as span:
        _set_attributes(
            span,
            {
                ATTR_TOOL_NAME: (tool_name or "unknown").strip(),
                ATTR_MCP_SERVER: (mcp_server or "").strip(),
                ATTR_RBAC_DECISION: status,
            },
        )
        tool = ToolSpan(span, tool_name=tool_name, started=started)
        try:
            yield tool
        finally:
            tool._finish()


def _scrub(text: str) -> str:
    """Secrets first, then structured PII: one pass of each, no raw value survives."""
    return scrub_pii(redact_text(text or ""), profile="observability", style="angle")


def _serialize_messages(messages: Sequence[Mapping[str, str]]) -> str:
    payload = [{"role": str(item.get("role", "")), "content": str(item.get("content", ""))} for item in messages]
    return _scrub(json.dumps(payload, ensure_ascii=False))[:_MAX_CAPTURE_CHARS]


@lru_cache(maxsize=2)
def _meter_instrument(name: str, unit: str, description: str) -> object | None:
    """Instruments are created once per process; ``None`` when the SDK is absent."""
    try:
        from opentelemetry import metrics
    except ImportError:  # pragma: no cover - otel is optional in minimal installs
        return None
    return metrics.get_meter("palatium_ai").create_histogram(name, unit=unit, description=description)


def _record_token_metric(direction: str, tokens: int) -> None:
    """``gen_ai.client.token.usage``; no-op when the meter provider is not configured."""
    if tokens <= 0:
        return
    instrument = _meter_instrument(
        "gen_ai.client.token.usage",
        "{token}",
        "Number of tokens used per GenAI operation.",
    )
    recorder = getattr(instrument, "record", None)
    if not callable(recorder):
        return
    recorder(int(tokens), {"gen_ai.token.type": direction})


def _record_operation_duration(*, operation: str, model: str, provider: str, seconds: float) -> None:
    """``gen_ai.client.operation.duration`` for a completed LLM/tool operation."""
    instrument = _meter_instrument(
        "gen_ai.client.operation.duration",
        "s",
        "GenAI operation duration.",
    )
    recorder = getattr(instrument, "record", None)
    if not callable(recorder):
        return
    recorder(
        max(0.0, float(seconds)),
        {
            "gen_ai.operation.name": operation,
            "gen_ai.request.model": model or "unknown",
            "gen_ai.provider.name": provider or "unknown",
        },
    )


__all__ = [
    "ATTR_AGENT_ROLE",
    "ATTR_CONVERSATION_ID",
    "ATTR_DURATION_MS",
    "ATTR_FINISH_REASONS",
    "ATTR_INPUT_MESSAGES",
    "ATTR_INPUT_TOKENS",
    "ATTR_MCP_SERVER",
    "ATTR_OUTPUT_MESSAGES",
    "ATTR_OUTPUT_TOKENS",
    "ATTR_POLICY_VERSION",
    "ATTR_PROMPT_VERSION",
    "ATTR_PROVIDER_NAME",
    "ATTR_RBAC_DECISION",
    "ATTR_REQUEST_MODEL",
    "ATTR_TEMPERATURE",
    "ATTR_TOOL_NAME",
    "ATTR_TURN_ID",
    "CHAT_SPAN_NAME",
    "TOOL_SPAN_NAME",
    "TURN_SPAN_NAME",
    "ChatSpan",
    "ToolSpan",
    "chat_span",
    "configure_gen_ai",
    "content_capture_enabled",
    "provider_name_from_model",
    "tool_span",
    "turn_span",
]
