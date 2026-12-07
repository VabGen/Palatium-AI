"""Closed completion-outcome counter is written on every harness settle."""

from __future__ import annotations

import pytest

from prometheus_client import REGISTRY

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage


class _FinishLLM:
    def __init__(self, finish_reason: str) -> None:
        self.finish_reason = finish_reason

    async def generate(self, *_args: object, **_kwargs: object) -> LLMCompletion:
        return LLMCompletion(
            content='{"task_kind":"social_conversation","requires_mcp":false,'
            '"candidate_capabilities":[],"grounding":"none","confidence":0.9,"reasoning":"x"}',
            model="m",
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            finish_reason=self.finish_reason,
        )


def _count(outcome: str) -> float:
    return float(REGISTRY.get_sample_value("palatium_llm_completion_outcome_total", {"outcome": outcome}) or 0.0)


@pytest.mark.asyncio()
async def test_complete_and_incomplete_outcomes_are_counted() -> None:
    before_complete = _count("complete")
    before_incomplete = _count("incomplete")

    await Harness(llm=_FinishLLM("stop")).call_llm(
        INTENT_CLASSIFIER_CONFIG,
        [ChatMessage(role="user", content="hi")],
    )
    await Harness(llm=_FinishLLM("length")).call_llm(
        INTENT_CLASSIFIER_CONFIG,
        [ChatMessage(role="user", content="hi")],
    )

    assert _count("complete") == before_complete + 1
    assert _count("incomplete") == before_incomplete + 1
