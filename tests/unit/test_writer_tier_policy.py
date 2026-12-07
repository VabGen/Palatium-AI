"""WriterTierPolicy + formatter_llm_config — policy.tier is not a dead knob (ADR 0028 / B)."""

from __future__ import annotations

from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG, formatter_llm_config
from palatium_ai.core.types.model_registry import runtime_tier_for
from palatium_ai.domain.policies.writer_tier import WriterTierPolicy


def test_runtime_tier_for_maps_abstract_to_agent_config_names() -> None:
    assert runtime_tier_for("fast") == "small"
    assert runtime_tier_for("standard") == "mid"
    assert runtime_tier_for("frontier") == "frontier"


def test_kill_switch_off_keeps_shipped_formatter_tier() -> None:
    decision = WriterTierPolicy.decide(abstract_tier="standard", enabled=False, fallback_tier="small")
    assert decision.model_tier == "small"
    assert decision.from_policy is False
    bound = formatter_llm_config(FORMATTER_CONFIG, abstract_tier="standard", enabled=False)
    assert bound is FORMATTER_CONFIG
    assert bound.model_tier == "small"


def test_kill_switch_on_applies_standard_as_mid() -> None:
    decision = WriterTierPolicy.decide(abstract_tier="standard", enabled=True, fallback_tier="small")
    assert decision.model_tier == "mid"
    assert decision.from_policy is True
    bound = formatter_llm_config(FORMATTER_CONFIG, abstract_tier="standard", enabled=True)
    assert bound is not FORMATTER_CONFIG
    assert bound.model_tier == "mid"


def test_kill_switch_on_applies_fast_as_small() -> None:
    bound = formatter_llm_config(FORMATTER_CONFIG, abstract_tier="fast", enabled=True)
    assert bound.model_tier == "small"
