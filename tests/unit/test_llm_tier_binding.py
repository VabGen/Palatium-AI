"""Unit tests for LLMConfig tier provider+model bindings."""

from __future__ import annotations

import os

import pytest

from palatium_ai.core.config.llm import LLMConfig

#: Every tier key the config reads. The "empty" case must mean empty *in this process*:
#: a baseline script that exported ``LLM_TIER_*`` into the parent shell used to leak into
#: this test and make it fail for an unrelated reason (owner decision 5).
_TIER_ENV_KEYS = (
    "LLM_TIER_NANO_PROVIDER",
    "LLM_TIER_NANO_MODEL",
    "LLM_TIER_SMALL_PROVIDER",
    "LLM_TIER_SMALL_MODEL",
    "LLM_TIER_MID_PROVIDER",
    "LLM_TIER_MID_MODEL",
    "LLM_TIER_FRONTIER_PROVIDER",
    "LLM_TIER_FRONTIER_MODEL",
    "LLM_TIER_DEEP_REASONING_PROVIDER",
    "LLM_TIER_DEEP_REASONING_MODEL",
)


def _clear_tier_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _TIER_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    # Anything else with the same prefix (a future tier) must not leak either.
    for key in [key for key in os.environ if key.startswith("LLM_TIER_")]:
        monkeypatch.delenv(key, raising=False)


def test_resolve_tier_binding_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_tier_env(monkeypatch)
    cfg = LLMConfig(_env_file=None, default_provider="ollama")  # type: ignore[call-arg]
    binding = cfg.resolve_tier_binding("small")
    assert binding.provider is None
    assert binding.model is None


def test_resolve_tier_binding_pair() -> None:
    cfg = LLMConfig(  # type: ignore[call-arg]
        _env_file=None,
        default_provider="ollama",
        tier_small_provider="openai",
        tier_small_model="gpt-4o-mini",
    )
    binding = cfg.resolve_tier_binding("small")
    assert binding.provider == "openai"
    assert binding.model == "gpt-4o-mini"


def test_invalid_tier_provider_rejected() -> None:
    with pytest.raises(ValueError, match="LLM_TIER_SMALL_PROVIDER"):
        LLMConfig(  # type: ignore[call-arg]
            _env_file=None,
            default_provider="ollama",
            tier_small_provider="not-a-provider",
        )
