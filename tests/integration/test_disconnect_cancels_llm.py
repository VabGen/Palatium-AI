"""Client disconnect cancels in-flight graph / LLM work (not only SSE emit)."""

from __future__ import annotations

import asyncio

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG
from palatium_ai.application.agents.llm_concurrency import reset_llm_concurrency_for_tests
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage
from palatium_ai.presentation.api.routers import intents as intents_router


class _BlockingLLM:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.cancelled_in_generate = asyncio.Event()
        self.finished = asyncio.Event()

    async def generate(self, *_args: object, **_kwargs: object) -> LLMCompletion:
        self.entered.set()
        try:
            await asyncio.sleep(30.0)
            self.finished.set()
            return LLMCompletion(
                content='{"task_kind":"social_conversation","requires_mcp":false,'
                '"candidate_capabilities":[],"grounding":"none","confidence":0.9,"reasoning":"x"}',
                model="m",
                usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                finish_reason="stop",
            )
        except asyncio.CancelledError:
            self.cancelled_in_generate.set()
            raise


@pytest.fixture(autouse=True)
def _reset_semaphore() -> None:
    reset_llm_concurrency_for_tests(limit=8)
    yield
    reset_llm_concurrency_for_tests()


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_disconnect_cancels_inflight_llm_and_graph() -> None:
    """Repro: a slow LLM must not finish after the client has gone."""
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    finished = asyncio.Event()
    hop_chunks: list[str] = []

    async def _slow_process_stream(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"event": "hop", "node": "intent", "task_id": "t1", "thread_id": "th1"}
        entered.set()
        try:
            await asyncio.sleep(30.0)
            finished.set()
            yield {"event": "result", "task_id": "t1", "thread_id": "th1", "result": {}}
        except asyncio.CancelledError:
            cancelled.set()
            raise

    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _slow_process_stream

    async def _is_disconnected() -> bool:
        return entered.is_set()

    request_mock = MagicMock()
    request_mock.is_disconnected = AsyncMock(side_effect=_is_disconnected)

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
        patch.object(intents_router, "_SSE_DISCONNECT_POLL_SECONDS", 0.05),
    ):
        body = intents_router.ClassifyIntentRequest(text="hi", thread_id="th1")
        response = await intents_router.process_intent_stream(body, request_mock)

        async def _consume() -> None:
            async for chunk in response.body_iterator:
                hop_chunks.append(  # noqa: PERF401 — collect until pump cancel
                    chunk if isinstance(chunk, str) else chunk.decode()
                )

        consume_task = asyncio.create_task(_consume())
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(consume_task, timeout=2.0)

    joined = "".join(hop_chunks)
    assert "event: hop" in joined
    assert "event: done" not in joined
    assert "event: result" not in joined
    await asyncio.wait_for(cancelled.wait(), timeout=2.0)
    assert not finished.is_set(), "in-flight work must not complete after disconnect"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_disconnect_cancels_call_llm_generate() -> None:
    """Disconnect must raise CancelledError inside harness.call_llm → llm.generate."""
    llm = _BlockingLLM()
    harness = Harness(llm=llm)
    hop_chunks: list[str] = []

    async def _process_stream(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"event": "hop", "node": "intent", "task_id": "t1", "thread_id": "th1"}
        await harness.call_llm(
            INTENT_CLASSIFIER_CONFIG,
            [ChatMessage(role="user", content="hi")],
        )
        yield {"event": "result", "task_id": "t1", "thread_id": "th1", "result": {}}

    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _process_stream

    async def _is_disconnected() -> bool:
        return llm.entered.is_set()

    request_mock = MagicMock()
    request_mock.is_disconnected = AsyncMock(side_effect=_is_disconnected)

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
        patch.object(intents_router, "_SSE_DISCONNECT_POLL_SECONDS", 0.05),
    ):
        body = intents_router.ClassifyIntentRequest(text="hi", thread_id="th1")
        response = await intents_router.process_intent_stream(body, request_mock)

        async def _consume() -> None:
            async for chunk in response.body_iterator:
                hop_chunks.append(  # noqa: PERF401 — collect until pump cancel
                    chunk if isinstance(chunk, str) else chunk.decode()
                )

        consume_task = asyncio.create_task(_consume())
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(consume_task, timeout=3.0)

    await asyncio.wait_for(llm.cancelled_in_generate.wait(), timeout=2.0)
    assert not llm.finished.is_set()
    assert "event: result" not in "".join(hop_chunks)
