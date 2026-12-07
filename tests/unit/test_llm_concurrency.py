"""Harness LLM semaphore respects budgets.max_concurrent_llm_calls."""

from __future__ import annotations

import asyncio

from time import monotonic

import pytest

from prometheus_client import REGISTRY

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG
from palatium_ai.application.agents.llm_concurrency import (
    acquire_llm_slot,
    reset_llm_concurrency_for_tests,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage


class _GateLLM:
    def __init__(self) -> None:
        self.started = 0
        self.max_seen = 0
        self._lock = asyncio.Lock()
        self._release = asyncio.Event()

    async def generate(self, *_args: object, **_kwargs: object) -> LLMCompletion:
        async with self._lock:
            self.started += 1
            self.max_seen = max(self.max_seen, self.started)
        await self._release.wait()
        async with self._lock:
            self.started -= 1
        return LLMCompletion(
            content='{"task_kind":"social_conversation","requires_mcp":false,'
            '"candidate_capabilities":[],"grounding":"none","confidence":0.9,"reasoning":"x"}',
            model="m",
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            finish_reason="stop",
        )


@pytest.fixture(autouse=True)
def _reset_semaphore() -> None:
    reset_llm_concurrency_for_tests(limit=2)
    yield
    reset_llm_concurrency_for_tests()


@pytest.mark.asyncio()
async def test_llm_semaphore_caps_concurrent_calls() -> None:
    llm = _GateLLM()
    harness = Harness(llm=llm)
    messages = [ChatMessage(role="user", content="hi")]

    async def one() -> None:
        await harness.call_llm(INTENT_CLASSIFIER_CONFIG, messages)

    tasks = [asyncio.create_task(one()) for _ in range(4)]
    await asyncio.sleep(0.05)
    assert llm.max_seen <= 2
    assert llm.started == 2
    llm._release.set()
    await asyncio.gather(*tasks)
    assert llm.max_seen == 2


@pytest.mark.asyncio()
async def test_free_slot_acquire_adds_no_delay_and_publishes_inflight() -> None:
    """When slots are free the semaphore must not pad latency; gauges track occupancy."""
    samples: list[float] = []
    for _ in range(5):
        started = monotonic()
        async with acquire_llm_slot():
            samples.append(monotonic() - started)
            in_flight = REGISTRY.get_sample_value(
                "palatium_llm_call_inflight",
                {"state": "in_flight"},
            )
            waiting = REGISTRY.get_sample_value(
                "palatium_llm_call_inflight",
                {"state": "waiting"},
            )
            assert in_flight == 1.0
            assert waiting == 0.0
    assert max(samples) < 0.05, f"free-slot acquire padded latency: {samples!r}"
    assert REGISTRY.get_sample_value("palatium_llm_call_inflight", {"state": "in_flight"}) == 0.0
    assert callable(agent_metrics.set_llm_call_inflight)
