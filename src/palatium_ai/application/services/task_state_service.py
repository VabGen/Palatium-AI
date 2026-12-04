# src/palatium_ai/application/services/task_state_service.py

"""Load/save session-scoped ``TaskState`` (Agent-N P3).

Sibling of ``TurnState`` in ``sessions.context`` — not a LangGraph channel that dies
with the turn checkpoint. Corrupt JSON fails closed to an empty state so the thread
keeps answering.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.turn.task_state import TASK_STATE_CONTEXT_KEY, TaskState, TaskStatePolicy

if TYPE_CHECKING:
    from palatium_ai.domain.ports.turn_state import TurnStateSessionPort
    from palatium_ai.domain.sessions.models import SessionRecord

logger = get_logger(__name__)


def project_task_state(session: SessionRecord | None, *, thread_id: str) -> TaskState:
    """Read ``TaskState`` from an already-loaded session row (no second fetch)."""
    tid = thread_id.strip()
    if session is None or not isinstance(session.context, dict):
        return TaskState(thread_id=tid)
    raw = session.context.get(TASK_STATE_CONTEXT_KEY)
    if raw is None or not isinstance(raw, dict):
        return TaskState(thread_id=tid)
    try:
        return TaskState.model_validate({**raw, "thread_id": tid})
    except ValidationError:
        logger.warning("task_state.load_corrupt", thread_id=tid)
        return TaskState(thread_id=tid)


class TaskStateService:
    """Begin-of-turn apply + end-of-turn persist for the open user_goal."""

    def __init__(self, *, sessions: TurnStateSessionPort) -> None:
        self._sessions = sessions

    async def begin(self, thread_id: str, *, user_text: str) -> TaskState:
        session = await self._sessions.get_by_thread_id(thread_id=thread_id)
        current = project_task_state(session, thread_id=thread_id)
        return TaskStatePolicy.apply_user_turn(current, thread_id=thread_id, user_text=user_text)

    async def commit(self, state: TaskState) -> TaskState:
        saved = state.model_copy(update={"version": state.version + 1})
        await self._sessions.touch_session(
            thread_id=state.thread_id,
            context_patch={TASK_STATE_CONTEXT_KEY: saved.model_dump(mode="json")},
        )
        logger.info(
            "task_state.saved",
            thread_id=state.thread_id,
            version=saved.version,
            goal_chars=len(saved.user_goal),
            subgoal_count=len(saved.subgoals),
            covered_count=len(saved.covered_sources),
        )
        return saved


__all__ = ["TaskStateService", "project_task_state"]
