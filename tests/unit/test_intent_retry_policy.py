# tests/unit/test_intent_retry_policy.py

"""D9-2 unit contracts: the gate, the decision and the failure tag.

Pure domain tests (no app, no settings): every branch of ``IntentRetryPolicy`` is pinned
here, and T-R1c lives in this file — the latency projection is the branch that decides
whether the retry is *physically* possible before D10 supplies real p95s.
"""

from __future__ import annotations

from typing import Final

import pytest

from palatium_ai.domain.policies.intent_retry import (
    INTENT_FAILURE_PREFIX,
    IntentRetryCalibration,
    IntentRetryGate,
    IntentRetryPolicy,
    intent_failure_kind,
)

_TODAY: Final = "2026-11-26"
_MODEL: Final = "qwen2.5:7b"


def _calibration(**overrides: object) -> IntentRetryCalibration:
    payload: dict[str, object] = {
        "measured_at": "2026-11-20",
        "max_age_days": 30,
        "model": _MODEL,
        "p95_classifier_ms": 400,
        "p95_writer_floor_ms": 600,
    }
    payload.update(overrides)
    return IntentRetryCalibration(**payload)  # type: ignore[arg-type]


def _open_gate(**overrides: object) -> IntentRetryGate:
    return IntentRetryGate(reason=None, calibration=_calibration(**overrides))


# --- gate: three distinct closed reasons, one open state -----------------------------


def test_a_missing_block_closes_the_gate_as_missing() -> None:
    gate = IntentRetryPolicy.gate(calibration=None, today=_TODAY, model=_MODEL)
    assert gate.reason == "missing"
    assert gate.is_open is False


def test_a_fresh_block_on_the_same_model_opens_the_gate() -> None:
    gate = IntentRetryPolicy.gate(calibration=_calibration(), today=_TODAY, model=_MODEL)
    assert gate.reason is None
    assert gate.is_open is True


def test_the_block_expires_strictly_after_its_max_age() -> None:
    """``measured_at + max_age_days == today`` is still fresh — the gate closes the next day."""
    calibration = _calibration(measured_at="2026-10-27", max_age_days=30)  # 2026-11-26
    assert IntentRetryPolicy.gate(calibration=calibration, today=_TODAY, model=_MODEL).is_open

    calibration = _calibration(measured_at="2026-10-26", max_age_days=30)  # 2026-11-25
    expired = IntentRetryPolicy.gate(calibration=calibration, today=_TODAY, model=_MODEL)
    assert expired.reason == "expired"
    assert expired.is_open is False


def test_a_different_or_unset_model_closes_the_gate_as_model_changed() -> None:
    other = IntentRetryPolicy.gate(calibration=_calibration(), today=_TODAY, model="another-model")
    assert other.reason == "model_changed"
    assert other.is_open is False

    unset = IntentRetryPolicy.gate(calibration=_calibration(), today=_TODAY, model=None)
    assert unset.reason == "model_changed"
    assert unset.is_open is False


def test_the_model_comparison_ignores_case_and_surrounding_space() -> None:
    gate = IntentRetryPolicy.gate(calibration=_calibration(), today=_TODAY, model=f"  {_MODEL.upper()} ")
    assert gate.is_open


# --- decision: one retry, only for the two failure classes that can answer ----------


@pytest.mark.parametrize("failure", ("invalid_json", "transient", "timeout"))
def test_a_retryable_failure_gets_exactly_one_retry(failure: str) -> None:
    decision = IntentRetryPolicy.decide(
        failure=failure,  # type: ignore[arg-type]
        gate=_open_gate(),
        already_retried=False,
        elapsed_ms=10,
        narrowest_latency_ms=10_000,
    )
    assert decision.outcome == "retried"
    assert decision.degraded_reason is None


@pytest.mark.parametrize("failure", ("refusal", "circuit_open"))
def test_an_answer_or_an_open_breaker_is_never_retried(failure: str) -> None:
    decision = IntentRetryPolicy.decide(
        failure=failure,  # type: ignore[arg-type]
        gate=_open_gate(),
        already_retried=False,
        elapsed_ms=0,
        narrowest_latency_ms=10_000,
    )
    assert decision.outcome == "not_retryable"
    assert decision.degraded_reason == failure


def test_a_second_failure_is_exhausted_and_degraded() -> None:
    decision = IntentRetryPolicy.decide(
        failure="invalid_json",
        gate=_open_gate(),
        already_retried=True,
        elapsed_ms=0,
        narrowest_latency_ms=10_000,
    )
    assert decision.outcome == "exhausted"
    assert decision.degraded_reason == "invalid_json"


def test_a_closed_gate_keeps_the_turns_own_failure_reason() -> None:
    """The gate reason is counted separately; the turn is degraded by what actually failed."""
    decision = IntentRetryPolicy.decide(
        failure="timeout",
        gate=IntentRetryGate(reason="missing", calibration=None),
        already_retried=False,
        elapsed_ms=0,
        narrowest_latency_ms=10_000,
    )
    assert decision.outcome == "not_retryable"
    assert decision.degraded_reason == "timeout"


def test_t_r1c_the_latency_projection_refuses_a_retry_that_would_overshoot() -> None:
    """T-R1c: elapsed + p95_classifier + p95_writer_floor > narrowest ⇒ no retry.

    400 + 600 + 1_100 = 2_100 > 2_000 (``capability_discovery``), so the retry is refused
    with ``latency_guard`` — the label T-R1c asserts. The node then records
    ``intent_retry_total{outcome="not_retryable"}`` for it (graph-level assertion lives in
    ``test_intent_retry_grants_one_retry.py``).
    """
    decision = IntentRetryPolicy.decide(
        failure="transient",
        gate=_open_gate(p95_classifier_ms=400, p95_writer_floor_ms=600),
        already_retried=False,
        elapsed_ms=1_100,
        narrowest_latency_ms=2_000,
    )
    assert decision.retry is False
    assert decision.outcome == "not_retryable"
    assert decision.degraded_reason == "latency_guard"


def test_the_latency_projection_is_inclusive_at_the_boundary() -> None:
    """``<=`` means an exactly-fitting turn is allowed; off-by-one here is a silent cap."""
    decision = IntentRetryPolicy.decide(
        failure="transient",
        gate=_open_gate(p95_classifier_ms=400, p95_writer_floor_ms=600),
        already_retried=False,
        elapsed_ms=1_000,
        narrowest_latency_ms=2_000,
    )
    assert decision.outcome == "retried"


def test_negative_elapsed_is_clamped_not_trusted() -> None:
    """A clock that reports a negative span must not buy headroom that does not exist."""
    decision = IntentRetryPolicy.decide(
        failure="transient",
        gate=_open_gate(p95_classifier_ms=400, p95_writer_floor_ms=600),
        already_retried=False,
        elapsed_ms=-5_000,
        narrowest_latency_ms=1_000,
    )
    assert decision.outcome == "retried"


# --- failure tagging: what the agent writes the node must be able to read ----------


def test_a_tagged_failure_is_read_back_with_its_kind() -> None:
    for kind in ("invalid_json", "transient", "timeout", "refusal", "circuit_open"):
        message = f"{INTENT_FAILURE_PREFIX}{kind}: provider said something"
        assert intent_failure_kind(status="failure", error_message=message) == kind


def test_the_harness_timeout_message_is_a_timeout() -> None:
    """The Harness writes this message, not the agent — the marker is shared on purpose."""
    assert intent_failure_kind(status="failure", error_message="Agent timed out after 20s") == "timeout"


@pytest.mark.parametrize(
    "status,message",
    (
        ("success", "anything"),
        ("partial", f"{INTENT_FAILURE_PREFIX}transient: x"),
        ("failure", None),
        ("failure", ""),
        ("failure", "ValueError: unexpected end of input"),
        ("failure", f"{INTENT_FAILURE_PREFIX}no_label: x"),
    ),
)
def test_an_unknown_or_successful_output_is_not_retryable(status: str, message: str | None) -> None:
    """Fail-closed: an unrecognised error is not evidence that a second call would answer."""
    assert intent_failure_kind(status=status, error_message=message) is None


def test_the_calibration_is_not_a_code_constant() -> None:
    """The numbers travel from the table; a default here would be a second source of truth."""
    calibration = _calibration()
    assert calibration.measured_at == "2026-11-20"
    assert calibration.p95_classifier_ms + calibration.p95_writer_floor_ms == 1_000
