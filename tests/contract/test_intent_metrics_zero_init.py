# tests/contract/test_intent_metrics_zero_init.py

"""T-D9e: the D9-2 series exist at zero before the first turn.

``prometheus_client`` creates a labelled series only after the first ``.labels(...)`` call,
so an unwarmed counter is *absent* — and ``increase()`` over a missing series is no-data,
which is indistinguishable from "nothing degraded ever happened". The boot path therefore
warms every closed-set series with ``.inc(0)`` / ``.set(0)`` (MASTER_PLAN §3.2.7 п.4).

Why value ``0`` is asserted as "the series is present with a value" rather than the literal
``0.0``: the counters live in a process-wide registry, so a test that ran earlier in the
same session may legitimately have incremented one. Presence + uniqueness is what the
warm-up owns; the exact zero is what a fresh process shows.
"""

from __future__ import annotations

from typing import Final

from prometheus_client import REGISTRY, generate_latest

from palatium_ai.core.types.w78_observability import (
    INTENT_DEGRADED_REASONS,
    INTENT_LABEL_DEFAULTED_KINDS,
    INTENT_RETRY_GATE_REASONS,
    RETRY_OUTCOMES,
)
from palatium_ai.presentation.app import create_app

_DEGRADED_SERIES: Final = tuple(sorted(INTENT_DEGRADED_REASONS))
_GATE_SERIES: Final = tuple(sorted(INTENT_RETRY_GATE_REASONS))


def _lines() -> list[str]:
    return generate_latest().decode().splitlines()


def test_t_d9e_the_boot_warms_every_closed_set_series_once() -> None:
    create_app()
    create_app()  # idempotent: `.inc(0)`/`.set(0)` may run on every boot
    lines = _lines()

    for reason in _DEGRADED_SERIES:
        matches = [line for line in lines if line.startswith(f'palatium_intent_degraded_total{{reason="{reason}"}}')]
        assert len(matches) == 1, f"degraded reason {reason!r} is not exported exactly once: {matches}"

    for outcome in sorted(RETRY_OUTCOMES):
        matches = [line for line in lines if line.startswith(f'palatium_intent_retry_total{{outcome="{outcome}"}}')]
        assert len(matches) == 1, f"retry outcome {outcome!r} is not exported exactly once: {matches}"

    for kind in sorted(INTENT_LABEL_DEFAULTED_KINDS):
        matches = [line for line in lines if line.startswith(f'palatium_intent_label_defaulted_total{{kind="{kind}"}}')]
        assert len(matches) == 1, f"defaulted kind {kind!r} is not exported exactly once: {matches}"

    for gate_reason in _GATE_SERIES:
        matches = [
            line for line in lines if line.startswith(f'palatium_intent_retry_gate_closed_total{{reason="{gate_reason}"}}')
        ]
        assert len(matches) == 1, f"gate reason {gate_reason!r} is not exported exactly once: {matches}"

    assert REGISTRY.get_sample_value("palatium_intent_retry_gate_closed_state") is not None, (
        "the label-free gate gauge must exist after boot (the 24h alert reads it)"
    )


def test_t_d9e_the_warmed_series_carry_a_value_not_an_empty_placeholder() -> None:
    """``generate_latest`` prints a float; an absent series prints nothing at all."""
    create_app()
    lines = _lines()
    for reason in _DEGRADED_SERIES:
        line = next(line for line in lines if line.startswith(f'palatium_intent_degraded_total{{reason="{reason}"}}'))
        value = float(line.rsplit(" ", 1)[1])
        assert value >= 0.0
