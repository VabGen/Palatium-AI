# src/palatium_ai/core/types/model_registry.py

"""Model tier → context token budget (065) — единственный источник."""

from __future__ import annotations

from typing import Literal, cast

# Abstract tiers (030 contract).
AbstractModelTier = Literal["frontier", "standard", "fast"]

# Runtime tiers used by AgentConfig today (mapped to abstract tiers below).
RuntimeModelTier = Literal["nano", "small", "mid", "frontier", "deep_reasoning"]

_CONTEXT_LIMIT_BY_ABSTRACT: dict[AbstractModelTier, int] = {
    "fast": 32_000,
    "standard": 128_000,
    "frontier": 200_000,
}

_RUNTIME_TO_ABSTRACT: dict[str, AbstractModelTier] = {
    "nano": "fast",
    "small": "fast",
    "mid": "standard",
    "frontier": "frontier",
    "deep_reasoning": "frontier",
    # 030 aliases (future agents).
    "fast": "fast",
    "standard": "standard",
}


def abstract_tier_for(runtime_tier: str) -> AbstractModelTier:
    """Map runtime AgentConfig.model_tier to abstract frontier|standard|fast."""
    key = (runtime_tier or "standard").strip().lower()
    return _RUNTIME_TO_ABSTRACT.get(key, "standard")


_ABSTRACT_TO_RUNTIME: dict[str, RuntimeModelTier] = {
    "fast": "small",
    "standard": "mid",
    "frontier": "frontier",
}

_RUNTIME_NAMES: frozenset[str] = frozenset({"nano", "small", "mid", "frontier", "deep_reasoning"})


def runtime_tier_for(abstract_tier: AbstractModelTier | str | None) -> RuntimeModelTier:
    """Map policy.yaml ``AbstractModelTier`` to AgentConfig runtime tier (ADR 0028 / B)."""
    key = (abstract_tier or "standard").strip().lower()
    mapped = _ABSTRACT_TO_RUNTIME.get(key)
    if mapped is not None:
        return mapped
    # Already a runtime name, or unknown → keep a safe default.
    if key in _RUNTIME_NAMES:
        return cast("RuntimeModelTier", key)
    return "mid"


def context_limit_tokens(*, model_tier: str) -> int:
    """JIT context budget for a model tier (065)."""
    abstract = abstract_tier_for(model_tier)
    return _CONTEXT_LIMIT_BY_ABSTRACT[abstract]
