"""Harness CostTracker attribution uses org_id_var / user_id_var (R-07)."""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG
from palatium_ai.core.logging.context import bind_log_context
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage


class _RecordingTracker:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    async def record(self, **kwargs: object) -> None:
        self.records.append(dict(kwargs))


class _OkLLM:
    async def generate(self, *_args: object, **_kwargs: object) -> LLMCompletion:
        return LLMCompletion(
            content="ok",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            cost_usd=0.01,
            finish_reason="stop",
        )


@pytest.mark.asyncio()
async def test_harness_records_org_and_user_from_context() -> None:
    tracker = _RecordingTracker()
    harness = Harness(llm=_OkLLM(), cost_tracker=tracker)  # type: ignore[arg-type]
    with bind_log_context(user_id="user-42", org_id="org-7"):
        await harness.call_llm(
            INTENT_CLASSIFIER_CONFIG,
            [ChatMessage(role="user", content="hi")],
        )

    assert len(tracker.records) == 1
    assert tracker.records[0]["user_id"] == "user-42"
    assert tracker.records[0]["org_id"] == "org-7"


@pytest.mark.asyncio()
async def test_harness_falls_back_when_context_unbound() -> None:
    tracker = _RecordingTracker()
    harness = Harness(llm=_OkLLM(), cost_tracker=tracker)  # type: ignore[arg-type]
    await harness.call_llm(
        INTENT_CLASSIFIER_CONFIG,
        [ChatMessage(role="user", content="hi")],
    )

    assert tracker.records[0]["user_id"] == "anonymous"
    assert tracker.records[0]["org_id"] == "default"
