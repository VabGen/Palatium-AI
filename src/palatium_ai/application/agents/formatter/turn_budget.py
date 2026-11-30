# src/palatium_ai/application/agents/formatter/turn_budget.py

"""One Formatter turn: absolute deadline + LLM-call ledger (C23 / F16).

The retry budgets nest (parse attempts × schema repairs × locale repairs × harness
``max_retries``), so a single turn could spend minutes after the answer had already
stopped being cheap. The hop budget usually fires first, but it is a *policy* gate that
may be disabled — the turn needs its own hard ceiling.

A contextvar keeps the ledger out of six signatures: ``run`` opens the turn, every
helper below sees the same object, and the counter is incremented at the two harness
choke points (``llm_stream.dispatch`` and the Formatter agent's own ``json_schema``
calls). The deadline is only ever checked *before starting another* call — a call that
is already running is never cut off, so a turn always keeps whatever answer it has.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from time import perf_counter

from palatium_ai.application.agents.formatter.config import FORMATTER_TURN_DEADLINE_SECONDS


@dataclass(slots=True)
class FormatterTurnBudget:
    """Wall-clock ceiling and call ledger for one Formatter turn."""

    deadline_seconds: float
    started_at: float

    #: How many LLM calls the turn has started (each retry inside the harness is the
    #: harness's own business; this counts what the Formatter asked for).
    llm_calls: int = 0
    #: True when the deadline forced a repair to be skipped, i.e. the ceiling actually
    #: changed the answer. A turn that merely *ends* after the deadline is not a hit.
    deadline_hit: bool = False

    def elapsed_seconds(self) -> float:
        return perf_counter() - self.started_at

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_seconds - self.elapsed_seconds())

    def expired(self) -> bool:
        return self.remaining_seconds() <= 0.0

    def note_llm_call(self) -> None:
        self.llm_calls += 1

    def note_deadline_hit(self) -> None:
        self.deadline_hit = True


_ACTIVE_TURN: ContextVar[FormatterTurnBudget | None] = ContextVar(
    "formatter_turn_budget",
    default=None,
)

TurnToken = Token[FormatterTurnBudget | None]


def begin_turn(*, deadline_seconds: float | None = None) -> tuple[FormatterTurnBudget, TurnToken]:
    """Open a turn and make it visible to every nested helper."""
    budget = FormatterTurnBudget(
        deadline_seconds=FORMATTER_TURN_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds,
        started_at=perf_counter(),
    )
    return budget, _ACTIVE_TURN.set(budget)


def end_turn(token: TurnToken) -> None:
    """Close the turn opened with ``token`` (safe on any exit path)."""
    _ACTIVE_TURN.reset(token)


def current_turn() -> FormatterTurnBudget | None:
    return _ACTIVE_TURN.get()


def count_llm_call() -> None:
    """Charge one LLM call to the active turn (no-op outside a Formatter turn)."""
    turn = _ACTIVE_TURN.get()
    if turn is not None:
        turn.note_llm_call()


def turn_expired() -> bool:
    """True when the active turn has no time left; always False outside a turn.

    Outside a turn means the caller is not a Formatter turn (a script, a unit test that
    drives ``generate_document`` directly): a deadline there would be invented, so the
    old behaviour — no ceiling — is kept.
    """
    turn = _ACTIVE_TURN.get()
    return turn is not None and turn.expired()


def note_deadline_hit() -> None:
    """Record that the deadline changed the answer (skipped a repair)."""
    turn = _ACTIVE_TURN.get()
    if turn is not None:
        turn.note_deadline_hit()


__all__ = [
    "FormatterTurnBudget",
    "TurnToken",
    "begin_turn",
    "count_llm_call",
    "current_turn",
    "end_turn",
    "note_deadline_hit",
    "turn_expired",
]
