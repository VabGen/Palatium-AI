# tests/unit/test_answer_path_metric.py

"""Closed ``palatium_answer_path_total`` labels + finalize mapping (alive)."""

from __future__ import annotations

from prometheus_client import REGISTRY

from palatium_ai.application.services.intent_graph_runner import _answer_path_for_turn
from palatium_ai.core.observability.metrics import _ANSWER_PATHS, agent_metrics
from palatium_ai.domain.agents.formatter import FormatterTaskResult


def _value(path: str) -> float:
    return float(REGISTRY.get_sample_value("palatium_answer_path_total", {"path": path}) or 0.0)


def test_closed_answer_path_set_covers_production_owners() -> None:
    """Every emitting owner must be named; typos collapse to ``other`` (040)."""
    required = {
        "identity_reply",
        "profile_slot_answer",
        "memory_mutation",
        "clarification",
        "grounded_render",
        "worker_writer",
        "formatter_fast_path",
        "formatter_llm",
        "budget_exhausted",
        "other",
    }
    assert required <= _ANSWER_PATHS


def test_known_path_increments_and_unknown_collapses_to_other() -> None:
    before_identity = _value("identity_reply")
    before_other = _value("other")
    agent_metrics.record_answer_path(path="identity_reply")
    agent_metrics.record_answer_path(path="not_a_real_path")
    assert _value("identity_reply") == before_identity + 1
    assert _value("other") == before_other + 1


def test_answer_path_for_turn_prefers_stamp_over_structural_fallback() -> None:
    formatted = FormatterTaskResult(
        task_id="t1",
        agent_role="formatter",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=None,
    )
    stamped = _answer_path_for_turn({"answer_path": "grounded_render"}, formatted)
    assert stamped == "grounded_render"
    budget = _answer_path_for_turn({"budget_exhausted": "llm_calls"}, formatted)
    assert budget == "budget_exhausted"
    clarify = _answer_path_for_turn(
        {"requires_clarification": True, "clarification_reason": "clarification_source_required"},
        formatted,
    )
    assert clarify == "clarification"
    identity = _answer_path_for_turn({}, formatted.model_copy(update={"agent_role": "identity_reply"}))
    assert identity == "identity_reply"
    profile = _answer_path_for_turn(
        {"profile_slot_answer": {"slot": "user.display_name", "value": "гена"}},
        formatted.model_copy(update={"agent_role": "identity_reply"}),
    )
    assert profile == "profile_slot_answer"
