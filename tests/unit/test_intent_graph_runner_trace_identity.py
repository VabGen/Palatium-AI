"""A turn owns its trace id; the request contextvar must not leak into the next turn.

C1 defect from the 20.11 log: one ``trace_id`` covered several turns
(``88c7b5e7…`` on 0f62390d at 16:14:02 and 20d34550 at 16:14:14). The fallback in
``_prepare_graph_input`` read ``trace_id_var`` — a value bound once for the request —
so every later turn in the same context inherited the first turn's trace. That makes
``trace_id -> {turn_id}`` a many-to-one map and turns any trace-keyed metric into a
blend of unrelated turns (I14: ``trace_id`` is a transport fact, the turn is keyed by
``turn_id``).

The contract: an explicitly passed client trace id is preserved (propagation), and a
turn without one mints a fresh id — never the ambient request trace.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.intent_graph_runner import IntentGraphRunner
from palatium_ai.core.logging.context import trace_id_var


def test_a_turn_without_a_client_trace_mints_its_own_and_ignores_the_request_context() -> None:
    token = trace_id_var.set("request-trace")
    try:
        first = IntentGraphRunner._resolve_turn_trace_id(None)
        second = IntentGraphRunner._resolve_turn_trace_id(None)
    finally:
        trace_id_var.reset(token)

    assert first != "request-trace", "the request trace leaked into the turn (C1: trace -> several turns)"
    assert second != "request-trace", "the request trace leaked into the turn (C1: trace -> several turns)"
    assert first != second, "two turns shared one trace id"
    assert len(first) == 32, "a minted trace id is a uuid4 hex"
    assert len(second) == 32


def test_an_explicit_client_trace_is_still_propagated() -> None:
    assert IntentGraphRunner._resolve_turn_trace_id("client-trace") == "client-trace"


@pytest.mark.parametrize("blank", ("", "   "))
def test_a_blank_client_trace_mints_instead_of_being_used(blank: str) -> None:
    token = trace_id_var.set("request-trace")
    try:
        resolved = IntentGraphRunner._resolve_turn_trace_id(blank)
    finally:
        trace_id_var.reset(token)

    assert resolved != blank
    assert resolved != "request-trace"
    assert len(resolved) == 32
