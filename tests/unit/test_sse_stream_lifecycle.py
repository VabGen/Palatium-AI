"""SSE process_stream lifecycle: done after result; disconnect acloses generator."""

from __future__ import annotations

import asyncio

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from palatium_ai.presentation.api.routers import intents as intents_router

_sse_context_probe: ContextVar[str | None] = ContextVar("sse_context_probe", default=None)


@contextmanager
def _bind_sse_context_probe() -> Iterator[None]:
    """Mirrors turn_* ContextVar enter/exit across async-generator yields."""
    token = _sse_context_probe.set("active")
    try:
        yield
    finally:
        _sse_context_probe.reset(token)


async def _fake_process_stream(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
    yield {"event": "hop", "node": "researcher", "task_id": "t1", "thread_id": "th1"}
    yield {
        "event": "answer_delta",
        "delta": "OCR line one",
        "task_id": "t1",
        "thread_id": "th1",
    }
    yield {
        "event": "result",
        "task_id": "t1",
        "thread_id": "th1",
        "result": {"task_id": "t1", "status": "success"},
    }


@pytest.mark.asyncio()
async def test_process_stream_emits_done_after_result() -> None:
    app = FastAPI()
    app.include_router(intents_router.router, prefix="/intents")

    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _fake_process_stream

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
    ):
        transport = ASGITransport(app=app)
        async with (
            AsyncClient(transport=transport, base_url="http://test") as client,
            client.stream(
                "POST",
                "/intents/process/stream",
                json={"text": "дай текст", "thread_id": "th1"},
            ) as response,
        ):
            assert response.status_code == 200
            body = ""
            async for chunk in response.aiter_text():
                body += chunk

    assert "event: answer_delta" in body
    assert "event: result" in body
    assert "event: done" in body
    assert body.rfind("event: done") > body.rfind("event: result")


@pytest.mark.asyncio()
async def test_process_stream_disconnect_aclose() -> None:
    closed = False
    hop_sent = asyncio.Event()

    async def _stream(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal closed
        try:
            yield {"event": "hop", "node": "intent", "task_id": "t1", "thread_id": "th1"}
            hop_sent.set()
            await asyncio.sleep(30.0)
            yield {"event": "hop", "node": "researcher", "task_id": "t1", "thread_id": "th1"}
        except asyncio.CancelledError:
            raise
        finally:
            closed = True

    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _stream

    async def _is_disconnected() -> bool:
        return hop_sent.is_set()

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
        chunks: list[str] = []

        async def _consume() -> None:
            async for chunk in response.body_iterator:
                chunks.append(  # noqa: PERF401 — collect until pump cancel
                    chunk if isinstance(chunk, str) else chunk.decode()
                )

        consume_task = asyncio.create_task(_consume())
        await asyncio.wait_for(hop_sent.wait(), timeout=2.0)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(consume_task, timeout=2.0)

    assert any("event: hop" in chunk for chunk in chunks)
    assert "event: done" not in "".join(chunks)
    assert closed is True


@pytest.mark.asyncio()
async def test_process_stream_contextvar_reset_stays_same_task() -> None:
    """Regression: advancing ``__anext__`` via ``create_task`` blew ContextVar.reset.

    Live symptom after a successful social turn::
        ValueError: Token was created in a different Context
    on ``turn_llm_negotiation`` / ``turn_budget_slot`` / … exit.
    """

    async def _stream(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        with _bind_sse_context_probe():
            yield {"event": "hop", "node": "intent", "task_id": "t1", "thread_id": "th1"}
            yield {
                "event": "result",
                "task_id": "t1",
                "thread_id": "th1",
                "result": {"task_id": "t1", "status": "success"},
            }

    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _stream
    request_mock = MagicMock()
    request_mock.is_disconnected = AsyncMock(return_value=False)

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
    ):
        body = intents_router.ClassifyIntentRequest(text="привет", thread_id="th1")
        response = await intents_router.process_intent_stream(body, request_mock)
        chunks = [chunk if isinstance(chunk, str) else chunk.decode() async for chunk in response.body_iterator]

    joined = "".join(chunks)
    assert "event: hop" in joined
    assert "event: result" in joined
    assert "event: done" in joined
    assert _sse_context_probe.get() is None
