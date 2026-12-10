# src/palatium_ai/infrastructure/memory/dialog_turn_store.py

"""Postgres-backed DialogTurnStore."""

from __future__ import annotations

import hashlib
import json

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from palatium_ai.domain.memory.ports import ThreadDeletion, ThreadPage
from palatium_ai.domain.memory.replay import ReplayPlan, plan_turn_replay
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow
from palatium_ai.infrastructure.database.models.dialog_turn import DialogTurnORM
from palatium_ai.infrastructure.database.models.session import SessionORM
from palatium_ai.infrastructure.database.thread_lock import lock_thread

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

#: Разделитель курсора. ``\x1f`` не встречается в id тредов и не ломает ``rsplit``.
_CURSOR_SEP = "\x1f"


class PostgresDialogTurnStore:
    """Implements DialogTurnStore against palatium_ai.dialog_turns."""

    #: Это настоящая таблица транскрипта: санация по ней требует ``prod_ratified``.
    is_production = True

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: DialogRole,
        content: str,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> DialogTurn:
        """Append one turn; returns persisted turn with seq."""
        async with self._session_factory() as session:
            # ``_next_seq`` — read-modify-write. Без блокировки два одновременных хода
            # получают один и тот же seq, и порядок реплик становится неоднозначным.
            await self._lock_thread(session, thread_id=thread_id)
            session_id = await self._resolve_session_id(session, thread_id=thread_id)
            next_seq = await self._next_seq(session, thread_id=thread_id)
            entity = DialogTurnORM(
                session_id=session_id,
                thread_id=thread_id,
                role=role,
                content=content,
                payload=payload,
                task_id=task_id,
                seq=next_seq,
            )
            session.add(entity)
            await session.commit()
            await session.refresh(entity)
            return _to_domain(entity)

    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        """Load last-K turns for a thread (oldest → newest)."""
        safe_limit = max(1, min(limit, 50))
        async with self._session_factory() as session:
            result = await session.execute(
                select(DialogTurnORM)
                .where(DialogTurnORM.thread_id == thread_id)
                .order_by(DialogTurnORM.seq.desc())
                .limit(safe_limit)
            )
            rows = list(result.scalars().all())
            rows.reverse()
            return DialogTurnWindow(
                thread_id=thread_id,
                turns=tuple(_to_domain(row) for row in rows),
                limit=safe_limit,
            )

    async def truncate_keeping(self, *, thread_id: str, keep: int) -> int:
        """Keep the first ``keep`` turns by ascending seq; delete the rest."""
        safe_keep = max(0, keep)
        async with self._session_factory() as session:
            await self._lock_thread(session, thread_id=thread_id)
            result = await session.execute(
                select(DialogTurnORM.seq).where(DialogTurnORM.thread_id == thread_id).order_by(DialogTurnORM.seq.asc())
            )
            seqs = [int(row[0]) for row in result.all()]
            if safe_keep >= len(seqs):
                return 0
            cutoff_seq = seqs[0] if safe_keep == 0 else seqs[safe_keep]
            # RETURNING instead of ``rowcount``: the async Result protocol does not
            # expose it, and the deleted rows are the exact count we must report.
            deleted = await session.execute(
                delete(DialogTurnORM)
                .where(
                    DialogTurnORM.thread_id == thread_id,
                    DialogTurnORM.seq >= cutoff_seq,
                )
                .returning(DialogTurnORM.id)
            )
            removed = len(deleted.all())
            await session.commit()
            return removed

    async def claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, Any] | None = None,
    ) -> ReplayPlan:
        """Atomic replay claim: plan under the thread lock, then delete/append once.

        The whole thread is read inside the transaction because the plan must see *every*
        earlier use of the id (a reused id earlier in the thread is not a replay). Deletion
        is by row id, so a hole in ``seq`` cannot widen it to a later turn.
        """
        async with self._session_factory() as session:
            await self._lock_thread(session, thread_id=thread_id)
            rows = await session.execute(
                select(DialogTurnORM).where(DialogTurnORM.thread_id == thread_id).order_by(DialogTurnORM.seq.asc())
            )
            turns = tuple(_to_domain(row) for row in rows.scalars().all())
            plan = plan_turn_replay(turns, task_id=task_id)
            if plan.delete_ids:
                await session.execute(
                    delete(DialogTurnORM).where(
                        DialogTurnORM.thread_id == thread_id,
                        DialogTurnORM.id.in_(plan.delete_ids),
                    )
                )
            if plan.append_user:
                session_id = await self._resolve_session_id(session, thread_id=thread_id)
                next_seq = await self._next_seq(session, thread_id=thread_id)
                session.add(
                    DialogTurnORM(
                        session_id=session_id,
                        thread_id=thread_id,
                        role="user",
                        content=content,
                        payload=payload,
                        task_id=task_id,
                        seq=next_seq,
                    )
                )
            await session.commit()
            return plan

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        """Страница тредов с репликами, keyset-курсор ``last_activity|thread_id``.

        ``limit + 1`` строк читаются, чтобы честно ответить «есть ли следующая страница»:
        курсор последней строки полной страницы — и есть продолжение. Пустая последняя
        страница возвращает ``next_cursor=None``.
        """
        safe_limit = max(1, limit)
        last_activity = func.max(DialogTurnORM.created_at).label("last_activity")
        stmt = select(DialogTurnORM.thread_id, last_activity).group_by(DialogTurnORM.thread_id)
        if cursor is not None:
            after_at, after_id = _parse_cursor(cursor)
            stmt = stmt.having(tuple_(last_activity, DialogTurnORM.thread_id) < tuple_(after_at, after_id))
        stmt = stmt.order_by(last_activity.desc(), DialogTurnORM.thread_id.desc()).limit(safe_limit + 1)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            rows = [(str(row[0]), row[1]) for row in result.all()]
        page = rows[:safe_limit]
        next_cursor = _encode_cursor(page[-1][1], page[-1][0]) if len(rows) > safe_limit and page else None
        return ThreadPage(thread_ids=tuple(thread_id for thread_id, _ in page), next_cursor=next_cursor)

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        """Все реплики треда по возрастанию ``seq`` — без окна, в отличие от чтения хода."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(DialogTurnORM).where(DialogTurnORM.thread_id == thread_id).order_by(DialogTurnORM.seq.asc())
            )
            return tuple(_to_domain(row) for row in result.scalars().all())

    async def delete_turns(self, *, thread_id: str, turn_ids: Sequence[UUID]) -> ThreadDeletion:
        """Удалить ровно перечисленные реплики и вернуть остаток из той же транзакции.

        Блокировка треда держится до коммита: между ``DELETE`` и ``SELECT`` остатка не
        может вклиниться другой писатель треда (санация, append, rewind). Счёт — по
        ``RETURNING``: ``rowcount`` в async-протоколе не гарантирован.
        """
        if not turn_ids:
            async with self._session_factory() as session:
                turns = await self._list_turns(session, thread_id=thread_id)
                digest = await self._context_digest(session, thread_id=thread_id)
            return ThreadDeletion(
                thread_id=thread_id,
                deleted_count=0,
                remaining=turns,
                context_digest_before=digest,
                context_digest_after=digest,
            )
        async with self._session_factory() as session:
            await self._lock_thread(session, thread_id=thread_id)
            # Обе пробы — под тем же замком и в той же транзакции, что и DELETE: иначе
            # проверка «TurnState не потерян» гонялась бы с живым ходом.
            before = await self._context_digest(session, thread_id=thread_id)
            deleted = await session.execute(
                delete(DialogTurnORM)
                .where(
                    DialogTurnORM.thread_id == thread_id,
                    DialogTurnORM.id.in_(turn_ids),
                )
                .returning(DialogTurnORM.id)
            )
            removed = len(deleted.all())
            remaining = await self._list_turns(session, thread_id=thread_id)
            after = await self._context_digest(session, thread_id=thread_id)
            await session.commit()
            return ThreadDeletion(
                thread_id=thread_id,
                deleted_count=removed,
                remaining=remaining,
                context_digest_before=before,
                context_digest_after=after,
            )

    async def insert_turns(self, *, thread_id: str, turns: Sequence[DialogTurn]) -> int:
        """Вставить реплики обратно (идемпотентно по ``id``): restore-drill и авто-откат.

        ``ON CONFLICT DO NOTHING`` — потому что восстановление не перезаписывает строку,
        которую кто-то успел дописать: id реплики — её идентичность, а не слот.
        Реплика без id не восстанавливается (её нечем адресовать) и не вставляется молча.
        """
        restorable = [turn for turn in turns if turn.id is not None]
        if not restorable:
            return 0
        async with self._session_factory() as session:
            await self._lock_thread(session, thread_id=thread_id)
            session_id = await self._resolve_session_id(session, thread_id=thread_id)
            now = datetime.now(UTC)
            values = [
                {
                    "id": turn.id,
                    "session_id": session_id,
                    "thread_id": thread_id,
                    "role": turn.role,
                    "content": turn.content,
                    "payload": turn.payload,
                    "task_id": turn.task_id,
                    "seq": turn.seq,
                    "created_at": turn.created_at or now,
                    "updated_at": now,
                }
                for turn in restorable
            ]
            inserted = await session.execute(
                pg_insert(DialogTurnORM).values(values).on_conflict_do_nothing(index_elements=["id"]).returning(DialogTurnORM.id)
            )
            count = len(inserted.all())
            await session.commit()
            return count

    async def _list_turns(self, session: AsyncSession, *, thread_id: str) -> tuple[DialogTurn, ...]:
        result = await session.execute(
            select(DialogTurnORM).where(DialogTurnORM.thread_id == thread_id).order_by(DialogTurnORM.seq.asc())
        )
        return tuple(_to_domain(row) for row in result.scalars().all())

    async def count_exact_content(self, *, content: str) -> int:
        """Сколько строк базы дословно равны тексту (ратификация реестра)."""
        async with self._session_factory() as session:
            result = await session.execute(select(func.count(DialogTurnORM.id)).where(DialogTurnORM.content == content))
            return int(result.scalar_one())

    async def read_session_context(self, *, thread_id: str) -> Mapping[str, object] | None:
        """``sessions.context`` треда — без диалога, только состояние хода."""
        async with self._session_factory() as session:
            result = await session.execute(select(SessionORM.context).where(SessionORM.thread_id == thread_id))
            context = result.scalar_one_or_none()
            return dict(context) if isinstance(context, dict) else None

    async def _context_digest(self, session: AsyncSession, *, thread_id: str) -> str | None:
        """Хеш ``sessions.context``: канонический JSON, без текста диалога в отчёте."""
        result = await session.execute(select(SessionORM.context).where(SessionORM.thread_id == thread_id))
        context = result.scalar_one_or_none()
        if context is None:
            return None
        canonical = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def _lock_thread(self, session: AsyncSession, *, thread_id: str) -> None:
        """Транзакционная адвизори-блокировка треда (общая с ``sessions.context``)."""
        await lock_thread(session, thread_id=thread_id)

    async def _resolve_session_id(self, session: AsyncSession, *, thread_id: str) -> object | None:
        result = await session.execute(select(SessionORM.id).where(SessionORM.thread_id == thread_id))
        return result.scalar_one_or_none()

    async def _next_seq(self, session: AsyncSession, *, thread_id: str) -> int:
        result = await session.execute(
            select(func.coalesce(func.max(DialogTurnORM.seq), -1)).where(DialogTurnORM.thread_id == thread_id)
        )
        current = result.scalar_one()
        return int(current) + 1


def _encode_cursor(last_activity: datetime | None, thread_id: str) -> str:
    stamp = (last_activity or datetime.now(UTC)).astimezone(UTC).isoformat()
    return f"{stamp}{_CURSOR_SEP}{thread_id}"


def _parse_cursor(cursor: str) -> tuple[datetime, str]:
    stamp, found, thread_id = cursor.partition(_CURSOR_SEP)
    if not found or not thread_id:
        msg = f"санация: курсор треда не разобран: {cursor[:120]!r}"
        raise ValueError(msg)
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError as exc:
        msg = f"санация: в курсоре треда не дата: {stamp[:64]!r}"
        raise ValueError(msg) from exc
    return parsed.astimezone(UTC), thread_id


def _to_domain(entity: DialogTurnORM) -> DialogTurn:
    return DialogTurn(
        id=entity.id,
        thread_id=entity.thread_id,
        role=cast("DialogRole", entity.role),
        content=entity.content,
        payload=dict(entity.payload) if entity.payload is not None else None,
        task_id=entity.task_id,
        seq=entity.seq,
        created_at=entity.created_at,
    )
