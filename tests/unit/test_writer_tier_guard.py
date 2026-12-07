"""writer_tier_from_policy + same upstream → error log + metric (ADR 0028 / B no-op)."""

from __future__ import annotations

from pathlib import Path

from palatium_ai.application.orchestration import policy, writer_tier_guard
from palatium_ai.core.observability.metrics import agent_metrics

_SAME = """
services:
  litellm:
    environment:
      TIER_SMALL_MODEL: "openai/generative-model"
      TIER_SMALL_API_BASE: ${QWEN_BASE_URL}
      TIER_MID_MODEL: "openai/generative-model"
      TIER_MID_API_BASE: ${QWEN_BASE_URL}
"""

_DIFFERENT = """
services:
  litellm:
    environment:
      TIER_SMALL_MODEL: "openai/generative-model"
      TIER_SMALL_API_BASE: ${QWEN_BASE_URL}
      TIER_MID_MODEL: "openai/larger-model"
      TIER_MID_API_BASE: ${QWEN_BASE_URL}
"""


def test_compose_detects_identical_upstream() -> None:
    assert writer_tier_guard.writer_tiers_share_upstream(compose_text=_SAME) is True
    assert writer_tier_guard.writer_tiers_share_upstream(compose_text=_DIFFERENT) is False


def test_noop_guard_silent_when_kill_switch_off(tmp_path: Path, monkeypatch: object) -> None:
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(_SAME, encoding="utf-8")
    monkeypatch.setattr(policy, "writer_tier_from_policy_enabled", lambda: False)
    before = agent_metrics.writer_tier_noop_count("same_upstream")
    assert writer_tier_guard.warn_if_writer_tier_noop(compose_path=compose) is False
    assert agent_metrics.writer_tier_noop_count("same_upstream") == before


def test_noop_guard_errors_when_enabled_and_same_upstream(tmp_path: Path, monkeypatch: object) -> None:
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(_SAME, encoding="utf-8")
    monkeypatch.setattr(policy, "writer_tier_from_policy_enabled", lambda: True)
    before = agent_metrics.writer_tier_noop_count("same_upstream")
    assert writer_tier_guard.warn_if_writer_tier_noop(compose_path=compose) is True
    assert agent_metrics.writer_tier_noop_count("same_upstream") == before + 1


def test_noop_guard_quiet_when_upstreams_differ(tmp_path: Path, monkeypatch: object) -> None:
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(_DIFFERENT, encoding="utf-8")
    monkeypatch.setattr(policy, "writer_tier_from_policy_enabled", lambda: True)
    before = agent_metrics.writer_tier_noop_count("same_upstream")
    assert writer_tier_guard.warn_if_writer_tier_noop(compose_path=compose) is False
    assert agent_metrics.writer_tier_noop_count("same_upstream") == before


def test_shipped_compose_pins_identical_small_and_mid() -> None:
    """Living pin: the stand's compose still makes selective mid a no-op."""
    text = writer_tier_guard._COMPOSE_DEFAULT.read_text(encoding="utf-8")
    assert writer_tier_guard.writer_tiers_share_upstream(compose_text=text) is True
