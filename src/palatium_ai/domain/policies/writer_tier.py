# src/palatium_ai/domain/policies/writer_tier.py

"""Formatter runtime tier from the turn-policy abstract tier (ADR 0028 stage 4 / B).

``policy.yaml`` stores ``AbstractModelTier`` (fast|standard|frontier). The Formatter
agent config still speaks runtime names (small|mid|…). This policy is the pure map
plus the kill-switch decision: when ``writer_tier_from_policy`` is false the shipped
``FORMATTER_CONFIG.model_tier`` stays in force and the YAML ``tier`` is decorative
for the writer (rollback without a code deploy).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.core.types.model_registry import AbstractModelTier, runtime_tier_for
from palatium_ai.domain.policies.types import ModelTier

#: Runtime tiers the Formatter is allowed to request (never nano / deep_reasoning).
_FORMATTER_RUNTIME: frozenset[ModelTier] = frozenset({"small", "mid", "frontier"})


class WriterTierDecision(BaseModel):
    """Outcome of WriterTierPolicy for one Formatter turn."""

    model_config = {"frozen": True}

    model_tier: ModelTier
    reason: str = Field(min_length=1, max_length=128)
    from_policy: bool


class WriterTierPolicy:
    """Pure domain policy: abstract turn-policy tier → Formatter runtime tier."""

    @classmethod
    def decide(
        cls,
        *,
        abstract_tier: AbstractModelTier | str | None,
        enabled: bool,
        fallback_tier: ModelTier = "small",
    ) -> WriterTierDecision:
        if not enabled:
            return WriterTierDecision(
                model_tier=fallback_tier,
                reason="writer_tier_from_policy:false",
                from_policy=False,
            )
        runtime = runtime_tier_for(abstract_tier)
        if runtime == "nano":
            clamped: ModelTier = "small"
        elif runtime == "deep_reasoning":
            clamped = "frontier"
        elif runtime in _FORMATTER_RUNTIME:
            clamped = runtime
        else:
            clamped = "mid"
        return WriterTierDecision(
            model_tier=clamped,
            reason=f"policy.tier:{abstract_tier or 'standard'}→{clamped}",
            from_policy=True,
        )
