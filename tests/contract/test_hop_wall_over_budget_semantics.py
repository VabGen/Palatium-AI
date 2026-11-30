# tests/contract/test_hop_wall_over_budget_semantics.py

"""``hop_wall_over_budget`` is an I/O marker, not a budget verdict (SPEC-004 §10 п.7).

The field name invites the reading "the turn took longer than its budget", and that
reading is what made the 2026-11-18 log look like 18 clean turns while 13 of them were
over. The code says otherwise (``core/observability/hop_timings.py``):

    hop_total_ms         = sum(hop durations)                 # wall clock inside the graph
    hop_io_ms            = attributed external I/O inside it
    hop_agent_ms         = hop_total_ms - hop_io_ms
    hop_budget_exceeded  = hop_agent_ms > budget
    hop_wall_over_budget = hop_total_ms > budget and not hop_budget_exceeded

so the two are complements by construction: ``wall_over_budget`` is only true when the
**agent work** fits and the excess came from documented external I/O (OCR/parse). It
cannot report a budget violation, and ``intent_graph_runner`` uses it merely to pick the
INFO ``agent.turn.slow_io`` branch instead of the WARNING ``agent.turn.slow`` one.

This file pins the truth table. If someone redefines the field as a real budget signal,
these cases go red on purpose — the SLO reads ``hop_total_ms``, and a rename
(``hop_io_slow``) is a separate observability PR.
"""

from __future__ import annotations

import pytest

from palatium_ai.core.observability.hop_timings import HopTimingCollector

_BUDGET_MS = 15_000


def _collector(*, node_ms: int, io_ms: int = 0) -> HopTimingCollector:
    """One node spanning ``node_ms``, of which ``io_ms`` is attributed to external I/O."""
    hop = HopTimingCollector(budget_ms=_BUDGET_MS, base_budget_ms=_BUDGET_MS)
    if node_ms:
        hop.record(node="researcher", agent="researcher", duration_ms=node_ms)
    if io_ms:
        hop.record_external_io(kind="attachment_parse", duration_ms=io_ms)
    return hop


@pytest.mark.parametrize(
    "node_ms,io_ms,exceeded,wall_over",
    (
        # (hop duration, I/O inside it, hop_budget_exceeded, hop_wall_over_budget)
        (5_000, 0, False, False),  # inside the budget on both clocks
        (30_000, 25_000, False, True),  # agent work fits (5 s); the wall is slow because of OCR
        (40_000, 0, True, False),  # genuine agent regression
        (65_000, 25_000, True, False),  # already exceeded: the field stays False
    ),
    ids=["within", "io_slow", "agent_slow", "agent_slow_plus_io"],
)
def test_wall_over_budget_is_the_complement_of_the_agent_verdict(
    node_ms: int,
    io_ms: int,
    *,
    exceeded: bool,
    wall_over: bool,
) -> None:
    status = _collector(node_ms=node_ms, io_ms=io_ms).budget_status()

    assert status["hop_budget_exceeded"] is exceeded
    assert status["hop_wall_over_budget"] is wall_over


def test_a_turn_over_budget_never_reports_wall_over_budget() -> None:
    """The reason the field cannot be the SLO axis: at 2.7x the budget it is ``False``.

    This is the 2026-11-18 shape (``hop_io_ms == 0`` in every turn): the wall clock equals
    the agent clock, ``exceeded`` is true, and ``wall_over_budget`` is false — so a gate on
    that field would have passed all 13 over-budget turns.
    """
    hop = _collector(node_ms=40_000)

    assert hop.io_ms() == 0
    assert hop.total_ms() == hop.agent_ms()
    assert hop.budget_status()["hop_budget_exceeded"] is True
    assert hop.budget_status()["hop_wall_over_budget"] is False


def test_the_budget_status_still_reports_the_measured_total() -> None:
    """What the SLO reads: ``hop_total_ms``, independent of which verdict flag fired."""
    status = _collector(node_ms=30_000, io_ms=25_000).budget_status()

    assert status["hop_total_ms"] == 30_000
    assert status["hop_agent_ms"] == 5_000
    assert status["hop_io_ms"] == 25_000
    assert status["hop_budget_ms"] == _BUDGET_MS
