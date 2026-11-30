# src/palatium_ai/domain/ports/llm.py

"""Порт доступа к LLM-провайдерам."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from typing import Any

    from pydantic import BaseModel

    from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
    from palatium_ai.domain.llm.models import (
        ChatMessage,
        LLMCompletion,
        LLMResponseFormat,
        LLMStreamDelta,
    )


class LLMPort(Protocol):
    """Контракт генерации текста через LLM.

    ``resolved_model`` обязателен: модель, которую адаптер отправит провайдеру по умолчанию.
    ``harness.llm_call model=None`` (SPEC-006 §1) — не «нет данных для лога», а потеря
    факта: адаптер его знает, поэтому порт обязан его назвать. Поле не заменяет
    ``completion.model`` (тот — ответ провайдера и может отличаться при фолбэке).
    """

    @property
    def resolved_model(self) -> str:
        """Model identifier actually sent to the provider when ``model`` is omitted."""
        ...

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        """Выполняет синхронную генерацию текста.

        ``response_schema`` — готовая JSON Schema, владелец которой находится вне агента
        (сегодня только дескриптор MCP-инструмента). Взаимоисключающа с ``response_model``.
        """
        ...

    def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        """Возвращает поток частичных ответов."""
        ...


class LlmCostEstimatorPort(Protocol):
    """Контракт оценки USD-стоимости completion (infra реализует через pricing tables)."""

    def __call__(
        self,
        *,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> float:
        """Return estimated USD cost, or 0.0 when unknown."""
        ...
