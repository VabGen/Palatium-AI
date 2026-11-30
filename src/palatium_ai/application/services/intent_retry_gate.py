# src/palatium_ai/application/services/intent_retry_gate.py

"""D9-2 wiring: read the calibration, evaluate the gate, record it once.

The pure rules live in ``domain/policies/intent_retry.py``; this module is the only place
that knows *where* the numbers and the model id come from. Keeping the two apart is what
lets T-R1c exercise the latency projection without ``Settings`` and lets the boot path
(T-R1e) evaluate the gate without touching the graph.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from palatium_ai.application.orchestration import policy
from palatium_ai.core.config.settings import get_settings
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.intent_retry import IntentRetryCalibration, IntentRetryGate, IntentRetryPolicy

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.policy import PolicyTable

logger = get_logger(__name__)

#: The Intent hop runs on the small tier (``intent_classifier/config.py``); the calibration
#: is only valid for the model this tier actually resolves to.
INTENT_TIER = "small"


def intent_retry_calibration(table: PolicyTable | None = None) -> IntentRetryCalibration | None:
    """The shipped block as a pure dataclass; ``None`` when the block is absent."""
    block = (table if table is not None else policy.shipped_policy()).intent_retry
    if block is None:
        return None
    return IntentRetryCalibration(
        measured_at=block.measured_at.isoformat(),
        max_age_days=block.max_age_days,
        model=block.model,
        p95_classifier_ms=block.p95_classifier_ms,
        p95_writer_floor_ms=block.p95_writer_floor_ms,
    )


def current_intent_retry_gate(
    *,
    table: PolicyTable | None = None,
    today: date | None = None,
    model: str | None = None,
) -> IntentRetryGate:
    """Evaluate the gate as the *process* sees it: shipped table, today, resolved model.

    ``model`` is a parameter rather than a lookup inside the policy so a test can pin the
    three closed reasons (missing/expired/model_changed) without editing env vars.
    """
    resolved_table = table if table is not None else policy.shipped_policy()
    resolved_today = (today if today is not None else datetime.now(tz=UTC).date()).isoformat()
    resolved_model = model if model is not None else get_settings().llm.resolve_tier_model(INTENT_TIER)
    return IntentRetryPolicy.gate(
        calibration=intent_retry_calibration(resolved_table),
        today=resolved_today,
        model=resolved_model,
    )


def narrowest_bound_latency_ms(table: PolicyTable | None = None) -> int:
    """Tightest ``latency_budget_ms`` among rows that own a writer.

    The retry's projection is fail-closed against *any* row the turn could be bound to
    after a successful classification (MASTER_PLAN §3.2.6 п.3), so the bound is the minimum,
    not the row of the intent that happened to be guessed.
    """
    rows = (table if table is not None else policy.shipped_policy()).intents.values()
    budgets = [row.latency_budget_ms for row in rows if row.writer is not None]
    return min(budgets) if budgets else 0


def record_intent_retry_gate(gate: IntentRetryGate) -> None:
    """Count the event and set the duration gauge; never raises on a closed gate."""
    agent_metrics.set_intent_retry_gate_closed(closed=not gate.is_open)
    if gate.reason is not None:
        agent_metrics.record_intent_retry_gate_closed(gate.reason)
    logger.info("intent_retry_gate", gate_open=gate.is_open, gate_reason=gate.reason)


def boot_intent_retry_gate(*, model: str | None = None) -> IntentRetryGate:
    """Startup check (``create_app``): evaluate + record, but never fail the boot.

    A missing/expired calib block is a *gate state*, not a config error — taking production
    down over a docs deadline is exactly what ``shadow_deadline`` refuses to do. The red
    contract test (T-R1d) is the enforcement, the log line is the visibility.

    ``model`` is passed by the caller that owns the resolved ``Settings`` (``create_app``),
    so a test app built with explicit settings is judged against *its* model, not a cached
    global one.
    """
    gate = current_intent_retry_gate(model=model)
    record_intent_retry_gate(gate)
    return gate


__all__ = [
    "INTENT_TIER",
    "boot_intent_retry_gate",
    "current_intent_retry_gate",
    "intent_retry_calibration",
    "narrowest_bound_latency_ms",
    "record_intent_retry_gate",
]
