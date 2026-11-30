# src/palatium_ai/application/services/turn_state_session_repo.py

"""``TurnStateRepo`` поверх ``sessions.context`` (SPEC-002 §12 п.1, Wave 9).

Почему не чекпоинтер. Ключ потока LangGraph — ``{thread_id}:{task_id}``
(`application/orchestration/run_config.py:31-37`), то есть чекпоинтер держит состояние
**одного хода** (это проверено: `tests/integration/test_turn_state_checkpoint_scope.py`).
Следующий ход получает пустой поток — и это не дефект, а решение: иначе новый ход
унаследовал бы чужие каналы (`execution`, `formatted`).

Почему sessions. У треда уже есть durable-владелец строки — `sessions` (UNIQUE `thread_id`,
JSONB `context`), и в нём уже живёт `pending_attachment_ids` — тот самый носитель
«с каким файлом мы работаем» между ходами (`intent_service.py:232-236`, `266-272`). Поэтому
`TurnState` становится **типизированной проекцией** этого ключа, а не вторым владельцем тех же
данных (050): новый ключ `turn_state` — источник истины, legacy-ключ читается для
совместимости и зеркалируется, пока существующий читатель не переключён.

Граница CAS (R1). Сравнение версии и запись выполняются в **одной** транзакции под
``pg_advisory_xact_lock`` по тому же ключу треда, что и писатели реплик
(``infrastructure/database/thread_lock.py``): ``touch_session`` получает
``expected_turn_state_version`` и при расхождении поднимает ``TurnStateVersionConflictError``.
Предварительный ``load`` перед вызовом оставлен как ранний отказ и запись в лог, но
доказательством не является — доказательство ниже, в адаптере. Разбор всех путей записи,
покрытие замком и остаточный долг — ``docs/specs/DEBT-session-state-cas.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from palatium_ai.application.services.intent_turn_helpers import (
    parse_pending_attachment_ids,
    serialize_pending_attachment_ids,
)
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.ports.turn_state import TurnStateSessionPort, TurnStateVersionConflictError
from palatium_ai.domain.turn.state import TurnState

if TYPE_CHECKING:
    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.domain.sessions.models import SessionRecord

logger = get_logger(__name__)

#: Authoritative key: the whole typed state as one JSON object.
TURN_STATE_CONTEXT_KEY = "turn_state"
#: Legacy carrier of the same fact (comma-separated UUIDs). Read for compatibility and kept in
#: sync until the existing reader in ``IntentService._pending_attachment_ids`` is switched over.
LEGACY_PENDING_ATTACHMENT_IDS_KEY = "pending_attachment_ids"


class SessionServiceTurnStateStore:
    """``TurnStateSessionPort`` over the application session service (live turn).

    The live turn already holds a ``SessionService`` (ownership checks, title, context
    patches) and no raw ``SessionStore``. The projection should not care which of the
    two it reads, so this adapter maps the two methods it needs in one place — a second
    copy of "how a thread row is read" would be the divergence 050 forbids.
    """

    def __init__(self, sessions: SessionService) -> None:
        self._sessions = sessions

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        return await self._sessions.get_session(thread_id=thread_id)

    async def touch_session(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        title: str | None = None,
        context_patch: dict[str, object] | None = None,
        status: str = "active",
        expected_turn_state_version: int | None = None,
    ) -> SessionRecord:
        return await self._sessions.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            title=title,
            context_patch=context_patch,
            status=status,
            expected_turn_state_version=expected_turn_state_version,
        )


class SessionContextTurnStateRepo:
    """TurnState stored in the thread's session row — durable across turns, versioned."""

    def __init__(self, *, sessions: TurnStateSessionPort, policy_version: str) -> None:
        if not policy_version.strip():
            msg = "policy_version is required: a fresh turn state has to name its policy table"
            raise ValueError(msg)
        self._sessions = sessions
        self._policy_version = policy_version.strip()

    async def load(self, thread_id: str) -> TurnState:
        """Return the stored state; legacy attachments project in; garbage yields a fresh state."""
        tid = thread_id.strip()
        session = await self._sessions.get_by_thread_id(thread_id=tid)
        return project_turn_state(session, thread_id=tid, policy_version=self._policy_version)

    async def save(self, state: TurnState, *, expected_version: int) -> TurnState:
        """Persist when the stored version is ``expected_version``; never silently overwrite."""
        if state.version != expected_version:
            msg = "state.version must equal expected_version: pass the version this turn read"
            raise ValueError(msg)
        current = await self.load(state.thread_id)
        if current.version != expected_version:
            logger.warning(
                "turn_state.version_conflict",
                thread_id=state.thread_id,
                expected_version=expected_version,
                stored_version=current.version,
            )
            raise TurnStateVersionConflictError(
                f"turn state for thread {state.thread_id!r} moved: expected version {expected_version}, stored {current.version}",
            )
        saved = state.model_copy(update={"version": expected_version + 1})
        await self._sessions.touch_session(
            thread_id=state.thread_id,
            context_patch={
                TURN_STATE_CONTEXT_KEY: saved.model_dump(mode="json"),
                # Mirror while a legacy reader still exists; the write of the legacy key stays
                # in this one place so retiring it is a single deletion.
                LEGACY_PENDING_ATTACHMENT_IDS_KEY: serialize_pending_attachment_ids(
                    list(saved.resolved_attachments),
                ),
            },
            # R1: версия сверяется в той же транзакции, что и запись, под advisory-замком
            # треда. Предварительный ``load`` выше — только ранний отказ и лог; он окно не
            # закрывает, потому что между ним и коммитом мог пройти второй ход.
            expected_turn_state_version=expected_version,
        )
        logger.info(
            "turn_state.saved",
            thread_id=state.thread_id,
            version=saved.version,
            active_document_id=str(saved.active_document_id) if saved.active_document_id else "",
            requirement_count=len(saved.requirements),
            resolved_count=len(saved.resolved_attachments),
        )
        return saved


def project_turn_state(
    session: SessionRecord | None,
    *,
    thread_id: str,
    policy_version: str,
) -> TurnState:
    """Прочитать ``TurnState`` из уже загруженной строки сессии (без второго запроса).

    Один владелец проекции: и ``SessionContextTurnStateRepo.load``, и вход хода в
    ``IntentGraphRunner`` (там сессия уже прочитана ради локали/скрытых ключей) получают
    состояние этой функцией. Второй экземпляр правила «как из ``sessions.context`` читается
    документ хода» разошёлся бы с первым молча (050).

    Битое хранимое состояние не ломает тред: fallback — проекция legacy-ключа или свежее
    ``version=0`` (резолвер спросит файл, это восстановимо), и это видно в логе.
    """
    tid = thread_id.strip()
    version = policy_version.strip()
    if not version:
        msg = "policy_version is required: a fresh turn state has to name its policy table"
        raise ValueError(msg)
    if session is None:
        return TurnState(thread_id=tid, policy_version=version)
    context = dict(session.context)
    raw = context.get(TURN_STATE_CONTEXT_KEY)
    if raw is not None and isinstance(raw, dict):
        try:
            return TurnState.model_validate({**raw, "thread_id": tid})
        except ValidationError:
            logger.warning("turn_state.load_corrupt", thread_id=tid)
    legacy = tuple(dict.fromkeys(parse_pending_attachment_ids(context.get(LEGACY_PENDING_ATTACHMENT_IDS_KEY))))
    if not legacy:
        return TurnState(thread_id=tid, policy_version=version)
    return TurnState(
        thread_id=tid,
        policy_version=version,
        resolved_attachments=legacy,
        # Один pending-файл не двусмыслен: он и есть документ хода. При двух и более
        # сохранённого ответа «какой» нет, и назначать его — воспроизвести дефект I6.
        active_document_id=legacy[0] if len(legacy) == 1 else None,
    )


__all__ = [
    "LEGACY_PENDING_ATTACHMENT_IDS_KEY",
    "TURN_STATE_CONTEXT_KEY",
    "SessionContextTurnStateRepo",
    "project_turn_state",
]
