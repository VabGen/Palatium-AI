# src/palatium_ai/application/services/turn_persistence.py

"""Per-turn switch: does this turn write its answer into the transcript?

One case must not: a duplicate replay of a turn that another request already claimed
(owner step 1.8). Two tabs replaying the same ``task_id`` would otherwise store two user
bubbles and two answers. The claim decides who owns the transcript; the other request
still runs (its tab is waiting for an answer) but writes nothing.

A ContextVar, like ``turn_response_cache``: the decision is per turn, and the append
happens deep inside the graph runner where threading a flag through every call would
turn a transcript concern into agent state.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_suppressed: ContextVar[bool] = ContextVar("turn_persistence_suppressed", default=False)


def is_turn_persistence_suppressed() -> bool:
    """True when the active turn must not append its assistant turn."""
    return _suppressed.get()


@contextmanager
def suppress_turn_persistence() -> Iterator[None]:
    token = _suppressed.set(True)
    try:
        yield
    finally:
        _suppressed.reset(token)


@contextmanager
def turn_persistence_gate(*, persist: bool) -> Iterator[None]:
    """Bind the turn's persistence decision for the duration of the turn."""
    if persist:
        yield
        return
    with suppress_turn_persistence():
        yield


__all__ = ["is_turn_persistence_suppressed", "suppress_turn_persistence", "turn_persistence_gate"]
