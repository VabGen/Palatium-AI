"""call_llm_stream uses shared RetryPolicy backoff (jitter), not bare 2**attempt."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from palatium_ai.application.agents.formatter import FORMATTER_CONFIG
from palatium_ai.application.agents.harness import Harness
from palatium_ai.domain.llm.models import ChatMessage, LLMStreamDelta, LLMUsage
from palatium_ai.domain.policies.llm_retry import SHARED_RETRY_MAX_DELAY_SECONDS, default_llm_retry_policy


class _FlakyThenOkStream:
    def __init__(self, *, failures: int) -> None:
        self.failures = failures
        self.attempts = 0

    async def generate_stream(
        self,
        *_args: object,
        **_kwargs: object,
    ) -> AsyncIterator[LLMStreamDelta]:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise TimeoutError("502 bad gateway")
            yield  # pragma: no cover — makes this an async generator for type checkers
        yield LLMStreamDelta(content='{"a":1}')
        yield LLMStreamDelta(
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            finish_reason="stop",
            model="m",
        )


@pytest.mark.asyncio()
async def test_stream_retries_n_transient_failures_with_shared_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []

    async def _sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr("palatium_ai.application.agents.harness.asyncio.sleep", _sleep)
    llm = _FlakyThenOkStream(failures=2)
    config = FORMATTER_CONFIG.model_copy(update={"max_retries": 3})
    harness = Harness(llm=llm)  # type: ignore[arg-type]

    completion = await harness.call_llm_stream(
        config,
        [ChatMessage(role="user", content="x")],
        response_format="json_schema",
        response_schema={
            "type": "object",
            "properties": {"a": {"type": "integer"}},
            "required": ["a"],
            "additionalProperties": False,
        },
    )

    assert completion.content == '{"a":1}'
    assert llm.attempts == 3
    assert len(sleeps) == 2
    policy = default_llm_retry_policy(max_attempts=3)
    assert policy.initial_delay_seconds == 1.0
    assert all(0.0 <= delay <= SHARED_RETRY_MAX_DELAY_SECONDS for delay in sleeps)
    # Not the old fixed ``2**attempt`` schedule (1, 2, 4…).
    assert sleeps != [1, 2]
