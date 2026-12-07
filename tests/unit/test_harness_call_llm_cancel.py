"""Disconnect must cancel the in-flight model call (CancelledError in generate)."""

from __future__ import annotations

import asyncio

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG
from palatium_ai.application.agents.llm_concurrency import reset_llm_concurrency_for_tests
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage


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


@pytest.mark.asyncio()
async def test_call_llm_cancelled_error_reaches_generate() -> None:
    """Prove cancel lands inside the network/generate await — not only the SSE pump."""
    llm = _BlockingLLM()
    harness = Harness(llm=llm)
    messages = [ChatMessage(role="user", content="hi")]

    task = asyncio.create_task(harness.call_llm(INTENT_CLASSIFIER_CONFIG, messages))
    await asyncio.wait_for(llm.entered.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.wait_for(llm.cancelled_in_generate.wait(), timeout=2.0)
    assert not llm.finished.is_set()
