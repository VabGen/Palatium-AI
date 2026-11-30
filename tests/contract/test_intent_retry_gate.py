# tests/contract/test_intent_retry_gate.py

"""T-R1d / T-R1e: the retry gate is closed for a reason, and the reason is observable.

Two contracts that must not be merged (MASTER_PLAN §3.2.7 п.2):

* freshness — a stale calibration block is a docs deadline, so the *test* goes red while
  the process keeps running (``shadow_deadline`` precedent);
* the model binding — numbers measured on another model are not this server's numbers.

The boot path records both and never raises: a missing block is the documented state until
D10 measures the p95s, not a config error.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Final

import pytest

from prometheus_client import REGISTRY

from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.policy import IntentRetryConfig, PolicyTable
from palatium_ai.application.services.intent_retry_gate import (
    INTENT_TIER,
    boot_intent_retry_gate,
    current_intent_retry_gate,
    record_intent_retry_gate,
)
from palatium_ai.core.config.settings import get_settings
from palatium_ai.domain.policies.intent_retry import IntentRetryPolicy

_MODEL: Final = "runtime-small-model"


def _counter(reason: str) -> float:
    return float(REGISTRY.get_sample_value("palatium_intent_retry_gate_closed_total", {"reason": reason}) or 0.0)


def _gauge() -> float:
    return float(REGISTRY.get_sample_value("palatium_intent_retry_gate_closed_state") or 0.0)


def _table_with(block: IntentRetryConfig | None) -> PolicyTable:
    return policy.shipped_policy().model_copy(update={"intent_retry": block})


def _block(**overrides: object) -> IntentRetryConfig:
    payload: dict[str, object] = {
        "measured_at": date(2026, 11, 20),
        "max_age_days": 30,
        "model": _MODEL,
        "p95_classifier_ms": 400,
        "p95_writer_floor_ms": 600,
    }
    payload.update(overrides)
    return IntentRetryConfig(**payload)  # type: ignore[arg-type]


def test_t_r1d_the_shipped_calibration_is_fresh_and_bound_to_the_running_model() -> None:
    """T-R1d: red as soon as a block ships stale, or opens on a model it was not measured on.

    An absent block is the *documented* state until D10 measures the p95s (MASTER_PLAN
    §3.2.7 п.3); the test then asserts that the gate is closed for that reason, so
    "the retry did not fire" cannot be read as a bug. The moment a block exists, the same
    test demands it be usable — that is the red gate for a forgotten recalibration.

    Two environment states, both pinned. A server that resolves no small-tier model (CI has
    no ``env/.env``) must close the gate as ``model_changed``: an empty tier is not evidence
    that the numbers fit whatever the adapter defaults to. Only a resolved, matching model
    may leave the gate open.
    """
    table = policy.shipped_policy()
    resolved_model = get_settings().llm.resolve_tier_model(INTENT_TIER)
    gate = current_intent_retry_gate(table=table)

    if table.intent_retry is None:
        assert gate.reason == "missing", "an absent block must close the gate as missing"
        return
    assert gate.reason != "expired", (
        f"shipped intent_retry expired: refresh measured_at (max_age_days="
        f"{table.intent_retry.max_age_days}) or the retry stays off while T-R1d is red (D10 owns the numbers)"
    )
    if resolved_model is None:
        assert gate.reason == "model_changed", (
            "this server resolves no small-tier model, so the calibration cannot be bound: "
            "the gate must be closed, never open on another model's numbers"
        )
        return
    assert gate.is_open, (
        f"shipped intent_retry is not usable ({gate.reason}): refresh measured_at/model "
        f"(block says {table.intent_retry.model!r}, server runs {resolved_model!r})"
    )


@pytest.mark.parametrize(
    "case,block,expected_reason",
    (
        ("missing", None, "missing"),
        ("expired", _block(measured_at=date(2020, 1, 1), max_age_days=30), "expired"),
        ("model_changed", _block(model="calibrated-on-another-model"), "model_changed"),
    ),
    ids=["missing", "expired", "model_changed"],
)
def test_t_r1e_a_closed_gate_is_counted_once_and_never_breaks_the_boot(
    case: str,
    block: IntentRetryConfig | None,
    expected_reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-R1e: exactly one event per boot, gauge == 1, no exception, and no retry."""
    table = _table_with(block)
    monkeypatch.setattr(policy, "shipped_policy", lambda: table)

    before = _counter(expected_reason)
    gate = boot_intent_retry_gate(model=_MODEL)  # must not raise

    assert gate.reason == expected_reason, f"{case}: wrong gate reason"
    assert _counter(expected_reason) == before + 1, f"{case}: the closed event was not counted"
    assert _gauge() == 1.0, f"{case}: the duration gauge must read 1 while closed"

    decision = IntentRetryPolicy.decide(
        failure="transient",
        gate=gate,
        already_retried=False,
        elapsed_ms=0,
        narrowest_latency_ms=10_000,
    )
    assert decision.retry is False, f"{case}: a closed gate must not retry"
    assert decision.degraded_reason == "transient", f"{case}: the turn keeps its own failure reason"


def test_a_fresh_matching_block_opens_the_gate_and_reports_zero() -> None:
    """The open state is observable too — otherwise "closed forever" looks healthy."""
    gate = IntentRetryPolicy.gate(calibration=None, today="2026-11-26", model=_MODEL)
    record_intent_retry_gate(gate)  # closed → 1
    assert _gauge() == 1.0

    fresh = IntentRetryConfig(
        measured_at=datetime.now(tz=UTC).date() - timedelta(days=1),
        max_age_days=30,
        model=_MODEL,
        p95_classifier_ms=400,
        p95_writer_floor_ms=600,
    )
    from palatium_ai.application.services.intent_retry_gate import intent_retry_calibration

    opened = IntentRetryPolicy.gate(
        calibration=intent_retry_calibration(_table_with(fresh)),
        today=datetime.now(tz=UTC).date().isoformat(),
        model=_MODEL,
    )
    record_intent_retry_gate(opened)
    assert opened.is_open
    assert _gauge() == 0.0
