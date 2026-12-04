# src/palatium_ai/core/observability/turn_tool_ledger.py

"""Per-turn tool call ledger (ContextVar) — feeds ``agent.turn.trace`` without graph state.

Filled from ``gen_ai.tool_span`` (ToolExecutor), so orchestration stays untouched.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TurnToolCall:
    """One tool invocation recorded for the turn trace."""

    name: str
    status: str  # allow|deny|ok|error|unknown
    mcp_server: str = ""


@dataclass
class TurnToolLedger:
    """Mutable list of tool calls for the active turn."""

    calls: list[TurnToolCall] = field(default_factory=list)

    def record(self, *, name: str, status: str, mcp_server: str = "") -> None:
        tool = (name or "").strip() or "unknown"
        self.calls.append(
            TurnToolCall(
                name=tool,
                status=(status or "unknown").strip() or "unknown",
                mcp_server=(mcp_server or "").strip(),
            )
        )

    def as_trace_tools(self) -> list[dict[str, str]]:
        return [
            {
                "name": call.name,
                "status": call.status,
                **({"mcp_server": call.mcp_server} if call.mcp_server else {}),
            }
            for call in self.calls
        ]


_LEDGER: ContextVar[TurnToolLedger | None] = ContextVar("turn_tool_ledger", default=None)
# Frozen after scope exit so finalize (outside the with-block) still sees the chain.
_SNAPSHOT: ContextVar[list[dict[str, str]] | None] = ContextVar("turn_tool_snapshot", default=None)


@contextmanager
def turn_tool_ledger_scope() -> Iterator[TurnToolLedger]:
    """Bind a fresh ledger for one turn; snapshot survives until the next scope."""
    ledger = TurnToolLedger()
    token: Token[TurnToolLedger | None] = _LEDGER.set(ledger)
    try:
        yield ledger
    finally:
        _SNAPSHOT.set(ledger.as_trace_tools())
        _LEDGER.reset(token)


def current_tool_ledger() -> TurnToolLedger | None:
    return _LEDGER.get()


def recorded_turn_tools() -> list[dict[str, str]]:
    """Active ledger if open, else the snapshot left by the last closed scope."""
    ledger = _LEDGER.get()
    if ledger is not None:
        return ledger.as_trace_tools()
    return list(_SNAPSHOT.get() or ())


def record_turn_tool(*, name: str, status: str, mcp_server: str = "") -> None:
    """No-op outside a turn scope — never raises into the request path."""
    ledger = _LEDGER.get()
    if ledger is None:
        return
    try:
        ledger.record(name=name, status=status, mcp_server=mcp_server)
    except Exception:  # noqa: BLE001 — observability must not break the turn
        return


__all__ = [
    "TurnToolCall",
    "TurnToolLedger",
    "current_tool_ledger",
    "record_turn_tool",
    "recorded_turn_tools",
    "turn_tool_ledger_scope",
]
