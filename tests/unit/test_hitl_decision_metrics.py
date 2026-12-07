"""H1: human HITL decisions are counted with closed labels only (ADR 0028 stage 4)."""

from __future__ import annotations

from palatium_ai.core.observability.metrics import AgentMetrics, agent_metrics


def test_hitl_decision_outcome_mapping_is_closed() -> None:
    assert AgentMetrics.hitl_decision_outcome_for_action(action_id="approve") == "approve"
    assert AgentMetrics.hitl_decision_outcome_for_action(action_id="confirm", action_kind="confirm") == "approve"
    assert AgentMetrics.hitl_decision_outcome_for_action(action_id="reject") == "deny"
    assert AgentMetrics.hitl_decision_outcome_for_action(action_id="dismiss") == "dismiss"
    assert AgentMetrics.hitl_decision_outcome_for_action(action_id="custom-xyz") == "other"


def test_hitl_decision_counter_folds_unknown_labels() -> None:
    before = agent_metrics.hitl_decision_count(outcome="other", purpose="unknown")
    agent_metrics.record_hitl_decision(outcome="not-a-real-outcome", purpose="also-fake")
    assert agent_metrics.hitl_decision_count(outcome="other", purpose="unknown") == before + 1
