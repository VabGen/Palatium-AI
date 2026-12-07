# src/palatium_ai/application/services/turn_attached_skills.py

"""Per-turn ContextVar for composer skill pins (stage 4 of the Skills surface).

Why a ContextVar and not graph state. The pins describe *this* turn only: they arrive with
the request and die with it, so putting them on ``AgentGraphState`` would checkpoint a
choice into Redis and replay it after an unrelated HITL resume. The same reasoning the
attachment context used (SB2): the entry that starts the turn binds the value, every agent
inside the turn reads it, and nothing outside the ``with`` block can see it.

The value is read by two owners only:

* ``ContextBuilder`` — the level-1 catalog marks the pinned rows, so the selector sees the
  user's choice instead of inferring it from a description overlap;
* ``skill_hydrate`` — the pinned bodies are fetched first, so attaching a skill changes the
  turn even when the ask shares no word with the skill's card.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token

from palatium_ai.domain.skills.attached import parse_attached_skill_names

_current: ContextVar[tuple[str, ...]] = ContextVar("turn_attached_skills", default=())


def current_attached_skills() -> tuple[str, ...]:
    """Pins bound to the active turn; empty tuple outside a turn or without pins."""
    return _current.get()


@contextmanager
def turn_attached_skills(names: Sequence[str] | None) -> Iterator[tuple[str, ...]]:
    """Bind the composer pins for one turn (invalid name → ``ValueError``)."""
    parsed = parse_attached_skill_names(names)
    token: Token[tuple[str, ...]] = _current.set(parsed)
    try:
        yield parsed
    finally:
        _current.reset(token)


__all__ = ["current_attached_skills", "turn_attached_skills"]
