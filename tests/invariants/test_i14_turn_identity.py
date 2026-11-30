# tests/invariants/test_i14_turn_identity.py

"""I14 — a turn is identified by ``turn_id``; ``trace_id`` is a transport fact (040).

Why this is an invariant and not a style rule. One HTTP request can carry several pieces of
work, and one logical turn can span two requests (a HITL resume is a new request for the same
turn). If telemetry keys a turn by ``trace_id``, then either two turns collapse into one
bundle or one turn is split in two — and H0 measured exactly that: two traces in the live
window each carried two turn ids (docs/audit/harness-audit-2026-11-20.md, T4).

The seam is the structlog processor: every event of a turn must be stamped with the turn's
``turn_id``, and the turn must carry the trace it actually executed under — not whatever the
enclosing request left in the contextvar.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| event stamping | ``core/logging/processors.py::add_context_vars`` | drop the ``turn_id`` block |
| turn binding | ``core/logging/context.py::bind_turn_log_context`` | stop binding ``trace_id`` |
| extract job | ``memory_keeper.run`` | drop ``bind_log_context`` (job calls lose trace) |

The turn's identity is not only the graph call. Pre-graph I/O (the attachment resolver, profile
capture, recall) and post-graph finalization (HITL minting, the turn-state write) belong to the
same turn and bind the same scope: ``IntentGraphRunner._prepare_graph_input`` /
``finalize_formatted_state``. Tests/contract covers that seam
(``test_turn_state_adoption.py::test_*_carries_the_turn_log_identity``) — the audit measured it
as ``untied=18/25`` resolver events before the fix (harness audit T15).
"""

from __future__ import annotations

from palatium_ai.core.logging.context import (
    bind_log_context,
    bind_turn_log_context,
    session_id_var,
    trace_id_var,
    turn_id_var,
)
from palatium_ai.core.logging.processors import add_context_vars


def _event() -> dict[str, object]:
    # ``add_context_vars`` only reads the context vars; the logger argument is unused.
    return add_context_vars(None, "info", {"event": "harness.llm_call"})  # type: ignore[arg-type]


def test_every_event_of_a_turn_is_stamped_with_its_turn_id() -> None:
    with bind_turn_log_context(session_id="thread-1", turn_id="turn-1", trace_id="trace-1"):
        event = _event()

        assert event["turn_id"] == "turn-1", "I14: a turn event without turn_id cannot be bundled"
        assert event["trace_id"] == "trace-1"
        assert event["session_id"] == "thread-1"


def test_the_turn_owns_its_trace_even_inside_a_reused_request_trace() -> None:
    """The turn's own trace wins; after the turn the request trace is restored untouched."""
    with bind_log_context(trace_id="request-trace"):
        with bind_turn_log_context(session_id="thread-1", turn_id="turn-1", trace_id="turn-trace"):
            assert trace_id_var.get() == "turn-trace"
            assert turn_id_var.get() == "turn-1"

        assert trace_id_var.get() == "request-trace", "the turn must not leak its binding upward"
        assert turn_id_var.get() is None


def test_a_background_job_gets_a_trace_and_no_turn_id() -> None:
    """An extract job is a unit of work, not a user turn: it must not inflate turn metrics."""
    with bind_log_context(trace_id="extract-job-1", session_id="thread-1"):
        event = _event()

        assert event["trace_id"] == "extract-job-1"
        assert "turn_id" not in event, "I14: a job must not be counted as a turn"


def test_the_processor_does_not_mint_a_turn_id_when_none_is_bound() -> None:
    """No turn context (transport logs) must stay honest instead of inventing an id."""
    assert "turn_id" not in _event()
    assert session_id_var.get() is None
