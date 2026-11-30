# tests/integration/test_turn_state_cas_concurrency.py

"""R1 закрыт: CAS версии ``TurnState`` живёт в Postgres, под замком треда (075).

Долг R1 (``docs/specs/DEBT-session-state-cas.md`` §6) звучал так: ``save`` делал
``load()`` → сравнение версии → ``touch_session()``, и замок брался только внутри
``touch_session``. Два хода могли оба пройти проверку версии, а затем по очереди
записать ``turn_state``: последний выигрывал, конфликт не обнаруживался.

Здесь это измеряется на реальном Postgres, а не на фейке, по трём независимым фактам:

1. Два **конкурентных** ``save`` с одним ``expected_version`` дают ровно один успех и
   один ``TurnStateVersionConflictError``; состояние победителя не потеряно.
   Каждый ход читает **снимок** строки, снятый до гонки (``_StaleReads``) — именно так
   выглядит прод: предварительный ``load`` конкурента уже прошёл, и поймать гонку может
   только сравнение внутри транзакции записи.
2. Замок транзакционный и виден **второму соединению** (``pg_try_advisory_xact_lock``):
   это доказывает, что сериализация в базе, а не в event loop одного процесса.
3. Санация (``delete_turns``) и запись состояния хода (``touch_session``) стоят в одной
   очереди на том же ключе: держатель ключа заставляет обе операции ждать. Это и есть
   «замок покрывает и санацию, и ход» из предусловия окна выкатки.
"""

from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.application.services.turn_state_session_repo import (
    TURN_STATE_CONTEXT_KEY,
    SessionContextTurnStateRepo,
    project_turn_state,
)
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.turn.state import TurnState
from palatium_ai.infrastructure.database.models.session import SessionORM
from palatium_ai.infrastructure.database.repositories import SessionRepository
from palatium_ai.infrastructure.database.thread_lock import THREAD_LOCK_NAMESPACE, lock_thread
from palatium_ai.infrastructure.memory.dialog_turn_store import PostgresDialogTurnStore

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

_POLICY = "policy-2026-11-18"
#: Сколько ждём, чтобы убедиться, что операция **не** прошла мимо замка. Четверть секунды —
#: на два порядка больше времени, за которое разблокированная запись доходит до Postgres.
_BLOCKED_WAIT_SECONDS = 0.25
_USER_ID = "r1-cas-test"


class _StaleReads:
    """Снимок строки, снятый до гонки, поверх **настоящей** записи в Postgres.

    Продовый сценарий R1: оба хода прочитали ``version=0`` до коммита соперника.
    Если бы CAS остался в сервисе, оба ``save`` прошли бы предварительную проверку и
    записали поверх друг друга. Здесь ``touch_session`` — реальный адаптер, поэтому
    падает (или не падает) именно проверка внутри транзакции под замком.
    """

    def __init__(self, repository: SessionRepository, snapshot: SessionRecord) -> None:
        self._repository = repository
        self._snapshot = snapshot

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        return self._snapshot if thread_id == self._snapshot.thread_id else None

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
        return await self._repository.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            title=title,
            context_patch=context_patch,
            status=status,
            expected_turn_state_version=expected_turn_state_version,
        )


def _factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _seed_turn_state(thread_id: str) -> dict[str, object]:
    return {TURN_STATE_CONTEXT_KEY: TurnState(thread_id=thread_id, policy_version=_POLICY).model_dump(mode="json")}


async def _drop_thread(engine: AsyncEngine, thread_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(delete(SessionORM).where(SessionORM.thread_id == thread_id))


async def _try_thread_lock(session: AsyncSession, *, thread_id: str) -> bool:
    result = await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:namespace), hashtext(:thread_id))"),
        {"namespace": THREAD_LOCK_NAMESPACE, "thread_id": thread_id},
    )
    return bool(result.scalar_one())


@pytest.mark.asyncio()
async def test_two_concurrent_saves_with_one_expected_version_have_exactly_one_winner(
    requires_database: str,
) -> None:
    """Два ``save`` на одну версию: один успех, один конфликт, состояние победителя цело."""
    engine_a = create_async_engine(requires_database)
    engine_b = create_async_engine(requires_database)
    thread_id = f"r1-cas-{uuid4()}"
    doc_a, doc_b = uuid4(), uuid4()
    try:
        seeder = SessionRepository(_factory(engine_a))
        snapshot = await seeder.touch_session(
            thread_id=thread_id,
            user_id=_USER_ID,
            context_patch=_seed_turn_state(thread_id),
        )

        repo_a = SessionContextTurnStateRepo(
            sessions=_StaleReads(SessionRepository(_factory(engine_a)), snapshot),
            policy_version=_POLICY,
        )
        repo_b = SessionContextTurnStateRepo(
            sessions=_StaleReads(SessionRepository(_factory(engine_b)), snapshot),
            policy_version=_POLICY,
        )
        state_a = (await repo_a.load(thread_id)).with_active_document(doc_a)
        state_b = (await repo_b.load(thread_id)).with_active_document(doc_b)

        results: Sequence[Any] = await asyncio.gather(
            repo_a.save(state_a, expected_version=0),
            repo_b.save(state_b, expected_version=0),
            return_exceptions=True,
        )

        winners = [item for item in results if isinstance(item, TurnState)]
        conflicts = [item for item in results if isinstance(item, TurnStateVersionConflictError)]
        assert len(winners) == 1, f"ровно один ход обязан выиграть, получено: {results!r}"
        assert len(conflicts) == 1, f"проигравший обязан получить конфликт версии, получено: {results!r}"

        winner = winners[0]
        final_row = await SessionRepository(_factory(engine_b)).get_by_thread_id(thread_id=thread_id)
        final = project_turn_state(final_row, thread_id=thread_id, policy_version=_POLICY)

        assert final.version == 1, "ровно один инкремент: второй save не должен был записать"
        assert final.active_document_id == winner.active_document_id
        assert final.active_document_id in {doc_a, doc_b}
        assert final.active_document_id in final.resolved_attachments
        # Проигравший не оставил свой документ: активным остался ровно документ победителя.
        assert final.resolved_attachments == (winner.active_document_id,)
    finally:
        await _drop_thread(engine_a, thread_id)
        await engine_a.dispose()
        await engine_b.dispose()


@pytest.mark.asyncio()
async def test_the_thread_lock_is_transaction_scoped_and_visible_to_another_connection(
    requires_database: str,
) -> None:
    """Замок держит Postgres: второе соединение его видит, значит это не asyncio-лок."""
    engine_a = create_async_engine(requires_database)
    engine_b = create_async_engine(requires_database)
    thread_id = f"r1-lock-{uuid4()}"
    other_thread_id = f"r1-lock-other-{uuid4()}"
    holder = _factory(engine_a)()
    probe = _factory(engine_b)()
    try:
        await lock_thread(holder, thread_id=thread_id)
        # Замок уже взят держателем; пробуем взять тот же ключ из другого соединения.
        assert await _try_thread_lock(probe, thread_id=thread_id) is False, (
            "ключ виден второму соединению — замок транзакционный, а не in-process"
        )
        assert await _try_thread_lock(probe, thread_id=other_thread_id) is True, "чужой тред не блокируется"
        await probe.rollback()

        await holder.rollback()
        assert await _try_thread_lock(probe, thread_id=thread_id) is True, "после коммита/отката ключ свободен"
    finally:
        await probe.rollback()
        await holder.close()
        await probe.close()
        await engine_a.dispose()
        await engine_b.dispose()


@pytest.mark.asyncio()
async def test_sanitation_and_the_turn_write_queue_on_the_same_thread_lock(requires_database: str) -> None:
    """Санация и живой ход сериализуются одним ключом — иначе ``--apply`` теряет ``TurnState``."""
    engine = create_async_engine(requires_database)
    factory = _factory(engine)
    thread_id = f"r1-shared-{uuid4()}"
    repository = SessionRepository(factory)
    store = PostgresDialogTurnStore(factory)
    holder = factory()
    try:
        await repository.touch_session(
            thread_id=thread_id,
            user_id=_USER_ID,
            context_patch=_seed_turn_state(thread_id),
        )
        await lock_thread(holder, thread_id=thread_id)

        sanitation = asyncio.create_task(store.delete_turns(thread_id=thread_id, turn_ids=(uuid4(),)))
        turn_write = asyncio.create_task(
            repository.touch_session(
                thread_id=thread_id,
                context_patch={"probe": "turn"},
                expected_turn_state_version=0,
            )
        )
        await asyncio.sleep(_BLOCKED_WAIT_SECONDS)
        assert not sanitation.done(), "DELETE реплик прошёл мимо замка записи состояния"
        assert not turn_write.done(), "запись состояния прошла мимо замка санации"

        await holder.rollback()

        deletion, row = await asyncio.gather(sanitation, turn_write)
        assert deletion.deleted_count == 0
        assert row.context["probe"] == "turn"
        assert row.context[TURN_STATE_CONTEXT_KEY] == _seed_turn_state(thread_id)[TURN_STATE_CONTEXT_KEY], (
            "санация не должна переписывать TurnState"
        )
    finally:
        await holder.close()
        await _drop_thread(engine, thread_id)
        await engine.dispose()
