"""``writer_tier_from_policy`` must drive Formatter model_tier when enabled (ADR 0028 / B).

A YAML ``tier: standard`` that never reaches ``AgentConfig.model_tier`` is a dead knob
(I12 / test_policy_knobs_have_readers class). This contract pins the live path:
kill-switch off → shipped small; on → abstract row maps into the agent that the
formatter node hands to the harness.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

from palatium_ai.application.agents.formatter import FormatterAgent
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.orchestration import nodes, policy, selectors
from palatium_ai.application.orchestration.policy import TurnPolicy
from palatium_ai.application.orchestration.state import AgentGraphState
from tests.support.invariants import read_source


def test_shipped_kill_switch_defaults_false() -> None:
    assert policy.writer_tier_from_policy_enabled() is False
    assert policy.shipped_policy().writer_tier_from_policy is False


def test_formatter_agent_for_turn_obeys_kill_switch(monkeypatch: Any) -> None:
    harness = MagicMock()
    agent = FormatterAgent(harness, FORMATTER_CONFIG)
    row = TurnPolicy(
        strategy="format_only",
        grounding="none",
        writer="formatter",
        tier="standard",
        max_llm_calls=3,
        latency_budget_ms=3000,
        budget_exhausted_writer="honest_exit",
    )
    monkeypatch.setattr(selectors, "turn_policy", lambda _state: row)
    state = cast("AgentGraphState", {})

    monkeypatch.setattr(policy, "writer_tier_from_policy_enabled", lambda: False)
    off = nodes._formatter_agent_for_turn(agent, state)
    assert off is agent
    assert off.config.model_tier == "small"

    monkeypatch.setattr(policy, "writer_tier_from_policy_enabled", lambda: True)
    on = nodes._formatter_agent_for_turn(agent, state)
    assert on is not agent
    assert on.config.model_tier == "mid"
    assert on.config.role == "formatter"


def test_writer_tier_from_policy_field_is_read_in_src() -> None:
    """Scanner-style pin: the kill-switch appears as a real product read, not only in YAML."""
    nodes_src = read_source(Path(nodes.__file__))
    policy_src = read_source(Path(policy.__file__))
    assert "writer_tier_from_policy_enabled" in policy_src
    assert "writer_tier_from_policy_enabled()" in nodes_src
