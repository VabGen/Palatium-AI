# tests/unit/test_intent_metrics_closed_sets.py

"""T-D9b: the D9-2 series have closed label sets and reuse the shared retry vocabulary.

A free-form label on ``palatium_intent_degraded_total`` would let a typo mint a series the
2 %-share rule never sees; a *new* retry-outcome type would split the vocabulary the rest of
the platform already reads (``core/types/w78_observability.py``). Both are contract, not
style, so both are pinned here.
"""

from __future__ import annotations

from typing import get_args, get_type_hints

from prometheus_client import REGISTRY, generate_latest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.types.w78_observability import (
    INTENT_DEGRADED_REASONS,
    INTENT_LABEL_DEFAULTED_KINDS,
    INTENT_RETRY_GATE_REASONS,
    RETRY_OUTCOMES,
    IntentDegradedReason,
    IntentLabelDefaultedKind,
    IntentRetryGateReason,
    RetryOutcome,
)
from palatium_ai.domain.policies.intent_retry import IntentRetryDecision

_SIX_DEGRADED_REASONS = {"invalid_json", "transient", "timeout", "refusal", "latency_guard", "circuit_open"}


def _value(name: str, labels: dict[str, str]) -> float:
    return float(REGISTRY.get_sample_value(name, labels) or 0.0)


def test_the_degraded_reason_set_is_the_six_documented_values() -> None:
    """MASTER_PLAN §3.2.6 п.4 names exactly six, and the warm-up iterates ``get_args``."""
    assert set(get_args(IntentDegradedReason)) == _SIX_DEGRADED_REASONS
    assert INTENT_DEGRADED_REASONS == _SIX_DEGRADED_REASONS


def test_the_gate_reason_and_label_kind_sets_are_closed() -> None:
    assert set(get_args(IntentRetryGateReason)) == {"missing", "expired", "model_changed"}
    assert set(get_args(IntentLabelDefaultedKind)) == {"absent", "unknown"}
    assert set(get_args(IntentRetryGateReason)) == INTENT_RETRY_GATE_REASONS
    assert set(get_args(IntentLabelDefaultedKind)) == INTENT_LABEL_DEFAULTED_KINDS


def test_the_decision_reuses_the_shared_retry_outcome_type() -> None:
    """No second outcome type: the node records what the rest of the platform records."""
    assert get_type_hints(IntentRetryDecision)["outcome"] is RetryOutcome
    assert {"retried", "exhausted", "not_retryable"} <= RETRY_OUTCOMES


def test_a_known_label_is_written_through() -> None:
    before = _value("palatium_intent_degraded_total", {"reason": "transient"})
    agent_metrics.record_intent_degraded("transient")
    assert _value("palatium_intent_degraded_total", {"reason": "transient"}) == before + 1

    retries_before = _value("palatium_intent_retry_total", {"outcome": "retried"})
    agent_metrics.record_intent_retry("retried")
    assert _value("palatium_intent_retry_total", {"outcome": "retried"}) == retries_before + 1


def test_an_unknown_label_never_mints_a_series() -> None:
    """Fail-closed write: an out-of-set label is dropped, not exported (040)."""
    agent_metrics.record_intent_degraded("bogus")  # type: ignore[arg-type]
    agent_metrics.record_intent_retry("bogus")  # type: ignore[arg-type]
    agent_metrics.record_intent_retry_gate_closed("bogus")  # type: ignore[arg-type]
    agent_metrics.record_intent_label_defaulted("bogus")  # type: ignore[arg-type]

    text = generate_latest().decode()
    assert 'reason="bogus"' not in text
    assert 'outcome="bogus"' not in text
    assert 'kind="bogus"' not in text
