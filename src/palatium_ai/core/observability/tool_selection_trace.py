# src/palatium_ai/core/observability/tool_selection_trace.py

"""ADR 0033: the bounded loop's stop reason travels to the turn trace.

The loop runs inside the Researcher worker; ``agent.turn.trace`` is emitted by the graph
runner. This contextvar is the seam between the two, and it carries **decision metadata
only** — stop reason, hop/step counts, tool refs, the verifier verdict. Never a tool body,
an id, or the ask: the trace already fingerprints the ask itself.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Loop verdicts the turn trace may quote (closed set — an operator greps these).
LOOP_VERDICTS: tuple[str, ...] = ("held", "revised", "miss_exhausted", "not_verified")


@dataclass(slots=True)
class ToolSelectionTrace:
    """One turn's bounded-loop record (mutated in place by the worker, read by the trace)."""

    stop_reason: str = ""
    hops: int = 0
    llm_calls: int = 0
    tokens: int = 0
    steps: list[str] = field(default_factory=list)
    #: Machine code of the rule a rejected step broke (empty when no step was rejected).
    rejection: str = ""
    #: Verifier verdict: one of :data:`LOOP_VERDICTS`, empty when the verifier never ran.
    verdict: str = ""


_current: ContextVar[ToolSelectionTrace | None] = ContextVar("tool_selection_trace", default=None)


@contextmanager
def tool_selection_trace_scope() -> Iterator[ToolSelectionTrace]:
    """Bind a fresh record for one turn (the graph runner owns the lifetime)."""
    trace = ToolSelectionTrace()
    token: Token[ToolSelectionTrace | None] = _current.set(trace)
    try:
        yield trace
    finally:
        _current.reset(token)


def current_tool_selection_trace() -> ToolSelectionTrace | None:
    return _current.get()


def record_tool_selection(
    *,
    stop_reason: str,
    hops: int,
    llm_calls: int,
    tokens: int,
    steps: tuple[str, ...] = (),
    rejection: str = "",
    verdict: str = "",
) -> None:
    """Fill the turn's record. No-op outside a turn scope (unit tests, CLI helpers)."""
    trace = _current.get()
    if trace is None:
        return
    trace.stop_reason = stop_reason
    trace.hops = hops
    trace.llm_calls = llm_calls
    trace.tokens = tokens
    trace.steps = [step for step in steps if step][:8]
    trace.rejection = rejection
    trace.verdict = verdict


def set_tool_selection_verdict(verdict: str) -> None:
    """Record the pre-delivery verifier's outcome without touching the stop reason."""
    trace = _current.get()
    if trace is not None:
        trace.verdict = verdict


def tool_selection_trace_fields() -> dict[str, object]:
    """Fields for ``build_turn_trace(extra=...)``; empty when the loop never ran."""
    trace = _current.get()
    if trace is None or not trace.stop_reason:
        return {}
    fields: dict[str, object] = {
        "tool_selection_stop": trace.stop_reason,
        "tool_selection_hops": trace.hops,
        "tool_selection_llm_calls": trace.llm_calls,
        "tool_selection_tokens": trace.tokens,
        "tool_selection_steps": list(trace.steps),
    }
    if trace.rejection:
        fields["tool_selection_rejection"] = trace.rejection
    if trace.verdict:
        fields["tool_selection_verdict"] = trace.verdict
    return fields


__all__ = [
    "LOOP_VERDICTS",
    "ToolSelectionTrace",
    "current_tool_selection_trace",
    "record_tool_selection",
    "set_tool_selection_verdict",
    "tool_selection_trace_fields",
    "tool_selection_trace_scope",
]
