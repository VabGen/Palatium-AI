# src/palatium_ai/application/agents/formatter/llm_stream.py

"""Formatter LLM stream / one-shot text completion (Hybrid SSE)."""

from __future__ import annotations

import asyncio
import contextlib

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from palatium_ai.application.agents.formatter.icon_sanitizer import sanitize_markdown_buffer
from palatium_ai.application.agents.formatter.stream_delta import FormatterMarkdownEmitter
from palatium_ai.application.agents.formatter.turn_budget import count_llm_call
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.llm.controls import TextVerbosity
    from palatium_ai.domain.ports.harness import HarnessPort

logger = get_logger(__name__)

DeltaCallback = Callable[[str], object]
FIRST_TOKEN_FALLBACK_SECONDS = 8.0
FALLBACK_PROSE_CHARS = 200


async def call_formatter_llm(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    max_tokens: int,
    worker_summary: str = "",
    allow_worker_fallback: bool = True,
    mute_stream: bool = False,
    verbosity: TextVerbosity | None = None,
) -> tuple[LLMCompletion, str]:
    """Stream GFM when an SSE bridge is bound; otherwise one-shot text completion.

    ``mute_stream`` buffers the completion without SSE deltas — used when a typed
    ``block_delta`` preview is already on screen and a Markdown restart would snap.
    """
    if mute_stream:
        return await complete(
            harness=harness,
            config=config,
            messages=messages,
            max_tokens=max_tokens,
            verbosity=verbosity,
        )

    emitter = FormatterMarkdownEmitter.bind()
    if emitter is None:
        return await complete(
            harness=harness,
            config=config,
            messages=messages,
            max_tokens=max_tokens,
            verbosity=verbosity,
        )

    if not allow_worker_fallback:
        # Single-writer formatter-owned turn: the worker draft is not the deliverable,
        # so painting it first would be replaced by this very stream (055).
        completion, _ = await complete(
            harness=harness,
            config=config,
            messages=messages,
            max_tokens=max_tokens,
            on_delta=emitter.on_delta,
            verbosity=verbosity,
        )
        markdown = emitter.finish() or sanitize_markdown_buffer(completion.content)
        return completion, markdown

    on_delta, cancel_watch = first_token_fallback_watch(
        emitter,
        worker_summary=worker_summary,
    )
    try:
        completion, _ = await complete(
            harness=harness,
            config=config,
            messages=messages,
            max_tokens=max_tokens,
            on_delta=on_delta,
            verbosity=verbosity,
        )
    finally:
        await cancel_watch()
    markdown = emitter.finish() or sanitize_markdown_buffer(completion.content)
    return completion, markdown


async def complete(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    max_tokens: int,
    on_delta: DeltaCallback | None = None,
    verbosity: TextVerbosity | None = None,
) -> tuple[LLMCompletion, str]:
    """Always request plain text; Markdown is parsed after the stream."""
    completion = await dispatch(
        harness=harness,
        config=config,
        messages=messages,
        max_tokens=max_tokens,
        on_delta=on_delta,
        verbosity=verbosity,
    )
    return completion, sanitize_markdown_buffer(completion.content)


async def dispatch(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    max_tokens: int,
    on_delta: DeltaCallback | None,
    verbosity: TextVerbosity | None = None,
) -> LLMCompletion:
    """The one place every Formatter text call goes through — charge the turn here (C23)."""
    count_llm_call()
    if on_delta is None:
        return await harness.call_llm(
            config,
            messages,
            response_format="text",
            response_model=None,
            max_tokens=max_tokens,
            verbosity=verbosity,
        )
    return await harness.call_llm_stream(
        config,
        messages,
        response_format="text",
        response_model=None,
        on_delta=on_delta,
        max_tokens=max_tokens,
        verbosity=verbosity,
    )


def _fallback_budget_seconds() -> float:
    """Prefer agent-module constant so tests can monkeypatch ``formatter.agent``."""
    from palatium_ai.application.agents.formatter import agent as formatter_agent

    return float(formatter_agent._FIRST_TOKEN_FALLBACK_SECONDS)


def first_token_fallback_watch(
    emitter: FormatterMarkdownEmitter,
    *,
    worker_summary: str,
) -> tuple[DeltaCallback, Callable[[], Awaitable[None]]]:
    """Emit worker prose if Formatter first token exceeds 8s (Phase 2).

    The preview is the worker draft, so it may carry a tool envelope the worker read.
    It goes through ``UntrustedEnvelopePolicy.preview``: an envelope-only draft paints
    nothing (a protocol header is not progress), and no ``<<`` run survives — the user
    must never see the start of an envelope, even for the 8 seconds before the answer
    (ADR 0025 / V3).
    """
    first_token = asyncio.Event()
    prose = UntrustedEnvelopePolicy.preview(worker_summary, max_chars=FALLBACK_PROSE_CHARS)

    async def _watch() -> None:
        if not prose:
            return
        budget = _fallback_budget_seconds()
        try:
            await asyncio.wait_for(first_token.wait(), timeout=budget)
        except TimeoutError:
            if not first_token.is_set():
                emitter.emit_fallback_prose(prose)
                logger.info(
                    "formatter.fallback_stream",
                    chars=len(prose),
                    budget_seconds=budget,
                )

    watch_task = asyncio.create_task(_watch())

    def on_delta(chunk: str) -> None:
        if chunk and not first_token.is_set():
            first_token.set()
        emitter.on_delta(chunk)

    async def cancel() -> None:
        if not first_token.is_set():
            first_token.set()
        if not watch_task.done():
            watch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watch_task

    return on_delta, cancel
