# src/palatium_ai/core/logging/context.py

"""Context variables for correlated structlog fields (040).

Three correlation scopes, never conflated:
- ``session_id`` — conversation (``thread_id``), spans many turns;
- ``turn_id`` — one user turn (graph ``task_id``; checkpoint key ``thread_id:turn_id``);
- ``trace_id`` — one HTTP/SSE request (OTel trace; a HITL resume is a new request
  for the same ``turn_id``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)
org_id_var: ContextVar[str | None] = ContextVar("org_id", default=None)
session_id_var: ContextVar[str | None] = ContextVar("session_id", default=None)
turn_id_var: ContextVar[str | None] = ContextVar("turn_id", default=None)

# Backward-compatible alias (deprecated — use trace_id_var).
request_id_var = trace_id_var


@contextmanager
def bind_turn_log_context(
    *,
    session_id: str,
    turn_id: str,
    trace_id: str | None = None,
) -> Iterator[None]:
    """Stamp ``session_id`` + ``turn_id`` on every log line of one graph turn.

    ``trace_id`` is bound explicitly when the turn already resolved its own one: a turn must
    carry the trace it was actually executed under, not whatever the enclosing request (or a
    reused client header) left in the contextvar. That keeps ``turn_id`` the identity of a
    turn and ``trace_id`` a transport fact (040, I14).
    """
    with bind_log_context(trace_id=trace_id, session_id=session_id, turn_id=turn_id):
        yield


@contextmanager
def bind_log_context(
    *,
    trace_id: str | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
) -> Iterator[None]:
    """Bind any subset of the correlation fields for the duration of a block.

    ``None`` means "leave the outer binding alone", so a caller that only knows the trace
    (an extract job has no turn) does not erase the fields it did not set. Each set is
    restored exactly, which is what makes nesting safe on the hot path.
    """
    tokens: list[tuple[ContextVar[str | None], Token[str | None]]] = []
    if trace_id is not None:
        tokens.append((trace_id_var, trace_id_var.set(trace_id)))
    if user_id is not None:
        tokens.append((user_id_var, user_id_var.set(user_id)))
    if org_id is not None:
        tokens.append((org_id_var, org_id_var.set(org_id)))
    if session_id is not None:
        tokens.append((session_id_var, session_id_var.set(session_id)))
    if turn_id is not None:
        tokens.append((turn_id_var, turn_id_var.set(turn_id)))
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
