"""C6: every successful LLM call leaves one cost record — counts and sum must reconcile.

Evidence from the 20.11 harness audit (T2): ``harness.llm_call`` fires before the request and
``cost_tracker.record`` after a billed completion, so a reader compares two counters per
``(trace, agent)``. That comparison is only meaningful if a call that completed with *no
resolvable price* still appears: an omitted row reads as "the attempt never produced a
completion", which is false.

Two halves, one rule — the number of records equals the number of successful calls, and the
sum of their ``cost_usd`` equals the turn's own cost total (the reconciliation reported by
``turn_tokens``). A zero-priced completion is a **known zero**, not a missing row.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.core.observability.cost_tracker import CostTracker
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from palatium_ai.domain.llm.models import LLMStreamDelta

_RESEARCHER = AgentConfig(name="researcher", role="researcher", model_tier="mid", max_retries=1)
_FORMATTER = AgentConfig(name="formatter", role="formatter", model_tier="mid", max_retries=1)


class _FakeRedis:
    """Only the two calls ``CostTracker.record`` makes; values are irrelevant to the count."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, float]] = []

    async def hincrbyfloat(self, key: str, field: str, value: float) -> float:
        self.writes.append((key, field, value))
        return value

    async def expire(self, key: str, ttl: int) -> bool:
        _ = key, ttl
        return True


class _PricedThenUnpricedLLM:
    """First call reports a price, second reports none — the case the old gate dropped."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def resolved_model(self) -> str:
        return "tier-mid"

    async def generate(self, messages: list[ChatMessage], **controls: object) -> LLMCompletion:
        _ = messages, controls
        self.calls += 1
        return LLMCompletion(
            content="ok",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            cost_usd=0.001234 if self.calls == 1 else None,
        )

    def generate_stream(self, *args: object, **kwargs: object) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs
        raise AssertionError("this double is never streamed")


@pytest.mark.asyncio()
async def test_every_successful_call_leaves_one_cost_record_with_matching_identity() -> None:
    import structlog.testing

    llm = _PricedThenUnpricedLLM()
    harness = Harness(llm=llm, cost_tracker=CostTracker(_FakeRedis()))  # type: ignore[arg-type]

    with structlog.testing.capture_logs() as logs, turn_token_usage():
        await harness.call_llm(_RESEARCHER, [ChatMessage(role="user", content="hi")])
        await harness.call_llm(_FORMATTER, [ChatMessage(role="user", content="hi")])

    calls = [entry for entry in logs if entry.get("event") == "harness.llm_call"]
    records = [entry for entry in logs if entry.get("event") == "cost_tracker.record"]

    assert len(calls) == 2
    assert len(records) == len(calls), "a completed call without a price still completed"
    assert [(str(entry["agent_role"]), str(entry["model"])) for entry in records] == [
        ("researcher", "tier-mid"),
        ("formatter", "tier-mid"),
    ]


@pytest.mark.asyncio()
async def test_the_records_sum_to_the_turn_cost_total() -> None:
    import structlog.testing

    llm = _PricedThenUnpricedLLM()
    harness = Harness(llm=llm, cost_tracker=CostTracker(_FakeRedis()))  # type: ignore[arg-type]

    with structlog.testing.capture_logs() as logs, turn_token_usage() as tokens:
        await harness.call_llm(_RESEARCHER, [ChatMessage(role="user", content="hi")])
        await harness.call_llm(_FORMATTER, [ChatMessage(role="user", content="hi")])

    records = [entry for entry in logs if entry.get("event") == "cost_tracker.record"]
    recorded_total = round(sum(float(entry["cost_usd"]) for entry in records), 6)

    assert recorded_total == pytest.approx(tokens.as_log_fields()["cost_usd_total"], abs=1e-9)
    assert recorded_total == pytest.approx(0.001234, abs=1e-9), "the unpriced call contributes a known zero"


@pytest.mark.asyncio()
async def test_a_zero_priced_record_does_not_create_a_redis_zero_row() -> None:
    """The ledger must show the call; the daily aggregate must not gain an empty field."""
    import structlog.testing

    redis = _FakeRedis()
    llm = _PricedThenUnpricedLLM()
    harness = Harness(llm=llm, cost_tracker=CostTracker(redis))  # type: ignore[arg-type]

    with structlog.testing.capture_logs():
        await harness.call_llm(_RESEARCHER, [ChatMessage(role="user", content="hi")])
        await harness.call_llm(_FORMATTER, [ChatMessage(role="user", content="hi")])

    assert [write[2] for write in redis.writes if write[1] == "researcher"] == [0.001234]
    assert not [write for write in redis.writes if write[2] == 0.0]
