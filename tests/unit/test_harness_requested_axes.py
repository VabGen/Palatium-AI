"""C5: the request-time log names its axes as *requested*, never as applied.

Evidence from the 20.11 log: ``harness.llm_call reasoning_effort=high`` at 13:03:16.211972,
then ``llm.params.negotiated dropped=['reasoning_effort']`` at 13:03:16.213072 — 1.1 ms
apart. The first line was read as "the model got high effort" when it meant "policy asked
for high effort"; what the provider received was the drop.

Two owners, no overlap:

* ``harness.llm_call`` is written *before* the request exists, so it can only report what
  was **requested** — the field names must say so.
* ``llm.params.negotiated`` is written by the adapter, which alone knows what was
  **applied**; it carries both payloads (``requested_params`` / ``applied_params``).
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

_CONFIG = AgentConfig(name="researcher", role="researcher", model_tier="mid", max_retries=1)


class _AnsweringLLM:
    """Records the controls it was handed — that is "what left the harness"."""

    def __init__(self) -> None:
        self.controls: list[dict[str, object]] = []

    @property
    def resolved_model(self) -> str:
        return "tier-mid"

    async def generate(self, messages: list[ChatMessage], **controls: object) -> LLMCompletion:
        _ = messages
        self.controls.append(controls)
        return LLMCompletion(
            content="ok",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=3, completion_tokens=1, total_tokens=4),
        )

    def generate_stream(self, *args: object, **kwargs: object) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs
        raise AssertionError("this double is never streamed")


@pytest.mark.asyncio()
async def test_the_request_line_names_its_axes_as_requested() -> None:
    import structlog.testing

    llm = _AnsweringLLM()
    harness = Harness(llm=llm)

    with structlog.testing.capture_logs() as logs:
        await harness.call_llm(
            _CONFIG,
            [ChatMessage(role="user", content="hi")],
            reasoning_effort="high",
        )

    attempt = next(entry for entry in logs if entry.get("event") == "harness.llm_call")
    assert attempt["requested_reasoning_effort"] == "high"
    assert attempt["requested_verbosity"] is None
    assert "reasoning_effort" not in attempt, "a bare name reads as applied: it was only requested"
    assert "verbosity" not in attempt
    # The value did leave the harness: the rename is a label fix, not a mute.
    assert llm.controls
    assert llm.controls[0]["reasoning_effort"] == "high"
