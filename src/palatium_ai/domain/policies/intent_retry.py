# src/palatium_ai/domain/policies/intent_retry.py

"""D9-2: one Intent retry, and the gate that keeps it closed until it is measured.

The Intent hop is the only model call every turn pays for. A transient gateway error or a
truncated JSON used to end the classification, and the turn fell back to the degraded
row (``knowledge_request``) — 3–4 more calls over a mislabelled intent (MASTER_PLAN
§3.2.6 п.5). One retry is cheap *when the turn can afford it*; the whole point of this
module is that "can afford" is a decision with data behind it, not a constant.

Pure by construction: no settings, no clock, no metrics. The caller passes today's date,
the calibration (or ``None`` when the block is missing), the model the small tier actually
resolves to, the turn's elapsed time and the narrowest bound row. That is what makes the
gate testable without a running app and keeps the boot path free of I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final, Literal, cast

from palatium_ai.core.types.w78_observability import IntentDegradedReason, IntentRetryGateReason, RetryOutcome
from palatium_ai.domain.agents.messages import AGENT_TIMEOUT_MARKER

#: The classifier tags its failures with this prefix so the node can tell a retryable
#: gateway/JSON failure from a refusal without parsing provider prose. Format:
#: ``intent_failure:<kind>:<human text>``.
INTENT_FAILURE_PREFIX: Final[str] = "intent_failure:"

#: Failures this node can name. ``circuit_open`` is not a classifier bug: the breaker
#: refused the call, and retrying into an open breaker is the load amplifier D9 exists to
#: avoid.
IntentFailureKind = Literal["invalid_json", "transient", "timeout", "refusal", "circuit_open"]

_INTENT_FAILURE_KINDS: Final[frozenset[str]] = frozenset({"invalid_json", "transient", "timeout", "refusal", "circuit_open"})

#: The only kinds worth a second call (MASTER_PLAN §3.2.6 п.3): a refusal is the same
#: answer twice (C25), an open breaker is a deliberate stop.
_RETRYABLE_KINDS: Final[frozenset[str]] = frozenset({"invalid_json", "transient", "timeout"})


@dataclass(frozen=True)
class IntentRetryCalibration:
    """The measured block from ``policy.yaml`` — provenance, not a code constant."""

    measured_at: str
    max_age_days: int
    model: str
    p95_classifier_ms: int
    p95_writer_floor_ms: int


@dataclass(frozen=True)
class IntentRetryGate:
    """Whether the retry may fire at all, and why not when it may not."""

    reason: IntentRetryGateReason | None
    calibration: IntentRetryCalibration | None

    @property
    def is_open(self) -> bool:
        return self.reason is None and self.calibration is not None


@dataclass(frozen=True)
class IntentRetryDecision:
    """One closed decision: retry or not, plus the label the metrics record."""

    outcome: RetryOutcome
    degraded_reason: IntentDegradedReason | None

    @property
    def retry(self) -> bool:
        return self.outcome == "retried"


_MISSING_GATE: Final[IntentRetryGate] = IntentRetryGate(reason="missing", calibration=None)


class IntentRetryPolicy:
    """Closed rules for the retry; every branch is pinned by a test (T-R1c/T-R1e)."""

    @staticmethod
    def gate(
        *,
        calibration: IntentRetryCalibration | None,
        today: str,
        model: str | None,
    ) -> IntentRetryGate:
        """Open only for a fresh block measured on the model this server runs.

        Two refusals that must not be merged (MASTER_PLAN §3.2.7 п.2): freshness is a docs
        deadline — it turns the gate red, it does not take the process down; the model
        binding needs settings, so the same call receives the resolved id. An unset model
        closes the gate: numbers measured on a model this server does not run are not this
        server's numbers.
        """
        if calibration is None:
            return _MISSING_GATE
        if _expired(calibration, today=today):
            return IntentRetryGate(reason="expired", calibration=None)
        if not model or calibration.model.strip().lower() != model.strip().lower():
            return IntentRetryGate(reason="model_changed", calibration=None)
        return IntentRetryGate(reason=None, calibration=calibration)

    @staticmethod
    def decide(
        *,
        failure: IntentFailureKind,
        gate: IntentRetryGate,
        already_retried: bool,
        elapsed_ms: int,
        narrowest_latency_ms: int,
    ) -> IntentRetryDecision:
        """One retry at most, and only when the projected turn still fits the bound row.

        The latency bound cannot be read from the row: ``current_headroom()`` is ``None``
        until the node binds the row, and the bind happens *after* classification
        (``nodes.py`` — ``bind_current_turn_budget``). So the projection is fail-closed on
        the narrowest row that could be bound after a successful retry (MASTER_PLAN
        §3.2.6 п.3). With today's numbers it never fits — the retry is off by construction
        until D10 measures the p95s, which is the expected state, not dead code.
        """
        if failure == "refusal":
            return IntentRetryDecision(outcome="not_retryable", degraded_reason="refusal")
        if failure == "circuit_open":
            return IntentRetryDecision(outcome="not_retryable", degraded_reason="circuit_open")
        if failure not in _RETRYABLE_KINDS:
            # Unreachable through the closed ``Literal``; kept explicit so a future kind
            # cannot become retryable by accident.
            return IntentRetryDecision(outcome="not_retryable", degraded_reason="transient")
        if already_retried:
            return IntentRetryDecision(outcome="exhausted", degraded_reason=failure)
        if not gate.is_open or gate.calibration is None:
            # A closed gate is not a degradation of its own: the turn is degraded by the
            # failure that happened, and the gate reason is counted separately.
            return IntentRetryDecision(outcome="not_retryable", degraded_reason=failure)
        projected_ms = max(0, elapsed_ms) + gate.calibration.p95_classifier_ms + gate.calibration.p95_writer_floor_ms
        if projected_ms > narrowest_latency_ms:
            return IntentRetryDecision(outcome="not_retryable", degraded_reason="latency_guard")
        return IntentRetryDecision(outcome="retried", degraded_reason=None)


def intent_failure_kind(*, status: str, error_message: str | None) -> IntentFailureKind | None:
    """Name the failure from an ``AgentOutput``; ``None`` means "no retryable failure".

    Success and partial are not retried here: a partial carries a verified payload (or a
    schema refusal that is deterministic), and re-asking the same prompt is what C25
    forbids. An untagged message is also ``None`` — fail-closed, because "unknown error"
    is not evidence that a second call would answer differently.
    """
    if status != "failure":
        return None
    message = (error_message or "").strip()
    if message.startswith(AGENT_TIMEOUT_MARKER):
        return "timeout"
    if not message.startswith(INTENT_FAILURE_PREFIX):
        return None
    raw_kind = message[len(INTENT_FAILURE_PREFIX) :].split(":", 1)[0].strip().lower()
    if raw_kind in _INTENT_FAILURE_KINDS:
        return cast("IntentFailureKind", raw_kind)
    return None


def _expired(calibration: IntentRetryCalibration, *, today: str) -> bool:
    """``measured_at + max_age_days < today`` (a block expiring today is still fresh)."""
    measured = date.fromisoformat(calibration.measured_at)
    return (date.fromisoformat(today) - measured).days > calibration.max_age_days


__all__ = [
    "AGENT_TIMEOUT_MARKER",
    "INTENT_FAILURE_PREFIX",
    "IntentDegradedReason",
    "IntentFailureKind",
    "IntentRetryCalibration",
    "IntentRetryDecision",
    "IntentRetryGate",
    "IntentRetryGateReason",
    "IntentRetryPolicy",
    "intent_failure_kind",
]
