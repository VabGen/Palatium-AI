# tests/invariants/test_i16_every_attempt_is_visible.py

"""I16 — every provider attempt is visible; ``llm_calls`` equals the number of attempts.

H0 found ``llm.attempt_failed = 0`` with ``max_retries`` up to 3 (audit T5). That is either
"no attempt failed" or "the counter is not wired" — and a reader cannot tell which. The guard
is that a retried call leaves one pre-send line per attempt and one failure line per failed
attempt, so the two numbers can be compared instead of guessed.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| pre-send attempt line | ``Harness._llm_generate_once`` | drop ``harness.llm_call`` |
| retry failure line | ``Harness`` retry hook | drop ``llm.attempt_failed`` |
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from palatium_ai.domain.llm.models import LLMStreamDelta

_CONFIG = AgentConfig(name="researcher", role="researcher", model_tier="mid", max_retries=3)


class _FlakyLLM:
    """Fails the first attempt with a retryable timeout, then answers."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def resolved_model(self) -> str:
        return "tier-mid"

    async def generate(self, messages: list[ChatMessage], **controls: object) -> LLMCompletion:
        _ = messages, controls
        self.calls += 1
        if self.calls == 1:
            raise TimeoutError("cold gateway")
        return LLMCompletion(
            content="ok",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=3, completion_tokens=1, total_tokens=4),
        )

    def generate_stream(self, *args: object, **kwargs: object) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs
        raise AssertionError("this double is never streamed")


@pytest.mark.asyncio()
async def test_a_retried_call_leaves_one_line_per_attempt() -> None:
    from structlog.testing import capture_logs

    llm = _FlakyLLM()
    harness = Harness(llm=llm)  # type: ignore[arg-type]

    with capture_logs() as logs:
        await harness.call_llm(_CONFIG, [ChatMessage(role="user", content="hi")])

    attempts = [entry for entry in logs if entry.get("event") == "harness.llm_call"]
    failures = [entry for entry in logs if entry.get("event") == "llm.attempt_failed"]

    assert llm.calls == 2
    assert len(attempts) == llm.calls, "I16: every pre-send attempt must be counted"
    assert sorted(int(entry["attempt"]) for entry in attempts) == [1, 2]
    assert len(failures) == 1, "I16: a failed attempt must be counted, not only retried"
    assert failures[0]["retrying"] is True
