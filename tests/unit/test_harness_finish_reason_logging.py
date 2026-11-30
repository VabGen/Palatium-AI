"""Every LLM call logs ``finish_reason`` — a length stop must not read as ``invalid_json``.

ADR-0015 / owner decision 2026-11-21. The 2026-11-20 incident was diagnosed as malformed
JSON because the log had no reason field: a truncated answer and an invalid answer are
different defects (one widens the budget, the other repairs the prompt). These tests pin
the event, its fields, and the ordering around the empty-answer guard.

The module logger renders the event to a string before stdlib logging sees it, so the
spy replaces that one attribute and inspects the event dict instead of the rendered line.

Mutation contract: delete ``_log_completion_outcome`` from either call path, or drop
``finish_reason``/``truncated`` from the payload, and a test here turns red.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from palatium_ai.application.agents import harness as harness_module
from palatium_ai.application.agents.harness import Harness
from palatium_ai.core.exceptions import AgentExecutionError
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.llm.models import (
    ChatMessage,
    LLMCompletion,
    LLMResponseFormat,
    LLMStreamDelta,
    LLMUsage,
)


class _LogSpy:
    """Records ``(event, fields)`` for every structlog call the harness makes."""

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
    """LLMPort double: one canned one-shot completion and one canned stream."""

    def __init__(self, *, completion: LLMCompletion, deltas: tuple[LLMStreamDelta, ...] = ()) -> None:
        self._completion = completion
        self._deltas = deltas

    @property
    def resolved_model(self) -> str:
        return "tier-small"

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, model, temperature, max_tokens, response_format, response_model, timeout_seconds, _controls
        return self._completion

    def generate_stream(
        self,
        *args: object,
        **kwargs: object,
    ) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs

        async def _iterate() -> AsyncIterator[LLMStreamDelta]:
            for delta in self._deltas:
                yield delta

        return _iterate()


_CONFIG = AgentConfig(
    name="formatter",
    role="formatter",
    model_tier="mid",
    allowed_tools=(),
    confidence_threshold=0.7,
    max_retries=1,
)

_MESSAGES = [ChatMessage(role="user", content="напиши проект ответа")]


def _harness(spy: _LogSpy, monkeypatch: pytest.MonkeyPatch, llm: _ScriptedLLM) -> Harness:
    monkeypatch.setattr(harness_module, "logger", spy)
    return Harness(llm=llm)


@pytest.mark.asyncio()
async def test_a_one_shot_length_stop_is_logged_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    completion = LLMCompletion(
        content='{"blocks": [',
        model="tier-small",
        usage=LLMUsage(completion_tokens=1536),
        finish_reason="length",
    )
    spy = _LogSpy()
    harness = _harness(spy, monkeypatch, _ScriptedLLM(completion=completion))

    await harness.call_llm(_CONFIG, _MESSAGES, response_format="json_schema", response_model=ContentDocument)

    outcome = spy.outcome()
    assert outcome["finish_reason"] == "length"
    assert outcome["truncated"] is True
    assert outcome["response_format"] == "json_schema"
    assert outcome["completion_tokens"] == 1536


@pytest.mark.asyncio()
async def test_a_stream_length_stop_is_logged_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deltas = (
        LLMStreamDelta(content='{"blocks": ['),
        LLMStreamDelta(finish_reason="max_output_tokens"),
    )
    spy = _LogSpy()
    harness = _harness(
        spy,
        monkeypatch,
        _ScriptedLLM(completion=LLMCompletion(content="", model="tier-small"), deltas=deltas),
    )

    await harness.call_llm_stream(_CONFIG, _MESSAGES, response_format="json_schema", response_model=ContentDocument)

    outcome = spy.outcome()
    assert outcome["finish_reason"] == "max_output_tokens"
    assert outcome["truncated"] is True


@pytest.mark.asyncio()
async def test_a_normal_stop_is_not_reported_as_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    completion = LLMCompletion(
        content='{"blocks": []}',
        model="tier-small",
        usage=LLMUsage(completion_tokens=42),
        finish_reason="stop",
    )
    spy = _LogSpy()
    harness = _harness(spy, monkeypatch, _ScriptedLLM(completion=completion))

    await harness.call_llm(_CONFIG, _MESSAGES, response_format="json_schema", response_model=ContentDocument)

    outcome = spy.outcome()
    assert outcome["finish_reason"] == "stop"
    assert outcome["truncated"] is False


@pytest.mark.asyncio()
async def test_an_empty_truncated_stream_is_logged_before_it_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stream that stopped on ``length`` and produced nothing is the lost-reason case."""
    deltas = (LLMStreamDelta(finish_reason="length"),)
    spy = _LogSpy()
    harness = _harness(
        spy,
        monkeypatch,
        _ScriptedLLM(completion=LLMCompletion(content="", model="tier-small"), deltas=deltas),
    )

    with pytest.raises(AgentExecutionError):
        await harness.call_llm_stream(_CONFIG, _MESSAGES, response_format="json_schema", response_model=ContentDocument)

    outcome = spy.outcome()
    assert outcome["finish_reason"] == "length"
