# src/palatium_ai/domain/memory/replay.py

"""Replay of a turn that died on a SED auth failure (owner step 1.8).

The widget heals ``sed_token_missing``/``sed_unauthorized`` by re-exchanging the host
token and repeating the **same** turn id exactly once. This module decides what a
repeated id is allowed to replace, as a pure function of the thread's turns — no I/O, no
clock, no model. The store only executes the returned plan, under its thread lock, in one
transaction.

Four outcomes, and the two that look alike are the ones that must not be confused:

* ``REPLAY`` — the newest turns are this id's user/assistant pair and the assistant
  carries a SED auth code: the pair is deleted (by id) and the retry appends its own
  user turn. This is the only case that deletes anything.
* ``IN_FLIGHT`` — the newest turn is this id's *user* turn and no answer exists yet:
  another tab already claimed the retry. Appending here is exactly the duplicate the
  claim exists to prevent, so nothing is written.
* ``ALREADY_DONE`` — this id's newest pair is a finished answer (successful assistant
  turn). A finished answer is never erased by a reused id, and its repeat is not stored
  twice.
* ``ORDINARY`` — no turns with this id: not a replay at all (a fresh id).
* ``REFUSED`` — this id appears earlier in the thread, or the doomed suffix is not a
  contiguous run of ``seq``. Fail-closed: the turn runs as an ordinary one and **nothing
  is deleted**. A partial ``seq`` loss (a hole inside the pair) means the pair cannot be
  proven complete, and guessing would erase the wrong rows.

Deletion is by turn id, never by a ``seq`` threshold. ``seq`` is contiguous per thread,
but a threshold (``seq >= keep``) would also delete anything appended after the failed
pair — a parallel tab's turn, for example — which is the "стирает чужое" failure.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from uuid import UUID

from palatium_ai.domain.mcp.tool_errors import SED_AUTH_CODES
from palatium_ai.domain.memory.turns import DialogTurn


class ReplayDecision(StrEnum):
    """What a repeated turn id may do to the transcript."""

    REPLAY = "replay"
    ORDINARY = "ordinary"
    IN_FLIGHT = "in_flight"
    ALREADY_DONE = "already_done"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class ReplayPlan:
    """The decision plus the exact rows it may touch."""

    decision: ReplayDecision
    delete_ids: tuple[UUID, ...] = ()
    #: Whether the retry stores its user turn. False for a duplicate replay: the turn is
    #: already in the transcript (in flight or finished) and a second copy is the bug.
    append_user: bool = True

    @property
    def is_duplicate(self) -> bool:
        return self.decision in {ReplayDecision.IN_FLIGHT, ReplayDecision.ALREADY_DONE}


def _has_sed_auth_marker(turn: DialogTurn) -> bool:
    return turn.role == "assistant" and isinstance(turn.payload, dict) and turn.payload.get("error_code") in SED_AUTH_CODES


def plan_turn_replay(turns: Sequence[DialogTurn], *, task_id: str) -> ReplayPlan:
    """Decide what a request carrying ``task_id`` may replace (see module docstring)."""
    if not task_id or not turns:
        return ReplayPlan(ReplayDecision.ORDINARY)

    tail_start = len(turns)
    while tail_start > 0 and turns[tail_start - 1].task_id == task_id:
        tail_start -= 1
    doomed = tuple(turns[tail_start:])
    if not doomed:
        return ReplayPlan(ReplayDecision.ORDINARY)

    # Same id earlier in the thread: a reused id is not a replay of the tail. Never erase.
    if any(turn.task_id == task_id for turn in turns[:tail_start]):
        return ReplayPlan(ReplayDecision.REFUSED)

    # A finished answer anywhere in the suffix wins over a failed marker: never delete it.
    if any(turn.role == "assistant" and not _has_sed_auth_marker(turn) for turn in doomed):
        return ReplayPlan(ReplayDecision.ALREADY_DONE, append_user=False)

    seqs = [turn.seq for turn in doomed]
    contiguous = all(right == left + 1 for left, right in pairwise(seqs))
    if not contiguous:
        # A hole inside the pair: it cannot be proven complete. Fail-closed, delete nothing.
        return ReplayPlan(ReplayDecision.REFUSED)

    has_user = any(turn.role == "user" for turn in doomed)
    if not has_user:
        # An answer without its ask is not a replay pair; deleting it would leave a hole.
        return ReplayPlan(ReplayDecision.REFUSED)

    if not any(_has_sed_auth_marker(turn) for turn in doomed):
        # User turn with no answer yet: another request owns this retry.
        return ReplayPlan(ReplayDecision.IN_FLIGHT, append_user=False)

    delete_ids = tuple(turn.id for turn in doomed if turn.id is not None)
    if len(delete_ids) != len(doomed):
        # A row without an id cannot be deleted precisely; delete nothing instead.
        return ReplayPlan(ReplayDecision.REFUSED)
    return ReplayPlan(ReplayDecision.REPLAY, delete_ids=delete_ids)


__all__ = ["ReplayDecision", "ReplayPlan", "plan_turn_replay"]
