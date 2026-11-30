# src/palatium_ai/infrastructure/database/repositories.py

"""SQLAlchemy repositories for persistence models."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, or_, select, update

from palatium_ai.domain.memory.clear_payload import MAX_CLEAR_THREADS
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.sessions.ownership import next_session_owner
from palatium_ai.infrastructure.database.models import McpToolCallORM, SessionORM
from palatium_ai.infrastructure.database.thread_lock import lock_thread

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _turn_state_version(context: dict[str, object] | None) -> int:
    """Версия ``context["turn_state"]`` для CAS. Отсутствие ключа — версия 0.

    Битое значение — конфликт, а не «ноль»: fail-closed важнее удобства, иначе повреждённая
    версия молча разрешила бы перезапись чужого состояния.
    """
    raw = (context or {}).get("turn_state")
    if raw is None:
        return 0
    if not isinstance(raw, dict):
        msg = "turn_state в sessions.context не объект: compare-and-swap невозможен"
        raise TurnStateVersionConflictError(msg)
    version = raw.get("version", 0)
    if not isinstance(version, int) or isinstance(version, bool):
        msg = f"turn_state.version не int: {type(version).__name__}; compare-and-swap невозможен"
        raise TurnStateVersionConflictError(msg)
    return version


def _session_record_from_orm(entity: SessionORM) -> SessionRecord:
    """Map SQLAlchemy session row to the domain boundary record."""
    raw_context = entity.context if isinstance(entity.context, dict) else {}
    return SessionRecord(
        id=entity.id,
        thread_id=entity.thread_id,
        user_id=entity.user_id,
        status=entity.status,
        title=entity.title,
        project_id=entity.project_id,
        context=dict(raw_context),
        created_at=entity.created_at,
        updated_at=entity.updated_at,
    )


class SessionRepository:
    """SQLAlchemy adapter implementing `SessionStore`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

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
        """Create or update a session identified by `thread_id`.

        Блокировка треда берётся **до** чтения строки и держится до коммита: без неё
        ``context_patch`` — потерянное обновление (два хода читают один словарь, побеждает
        последний коммит). Ключ тот же, что у писателей реплик (``lock_thread``), поэтому
        ``append_turn`` и запись состояния не расходятся между собой.

        ``expected_turn_state_version`` (R1): сравнение версии и запись выполняются в одной
        транзакции под этим замком. Проверка «прочитал и сравнил до вызова» окно не закрывает:
        между ней и коммитом второй ход успевает записать свою версию.
        """
        async with self._session_factory() as session:
            await lock_thread(session, thread_id=thread_id)
            existing = await self._get_orm_by_thread_id(thread_id=thread_id, session=session)
            if expected_turn_state_version is not None:
                stored_version = _turn_state_version(existing.context if existing is not None else None)
                if stored_version != expected_turn_state_version:
                    msg = (
                        f"turn state for thread {thread_id!r} moved: expected version "
                        f"{expected_turn_state_version}, stored {stored_version}"
                    )
                    raise TurnStateVersionConflictError(msg)
            if existing is None:
                entity = SessionORM(
                    thread_id=thread_id,
                    user_id=user_id,
                    title=title,
                    status=status,
                    context=dict(context_patch or {}),
                )
                session.add(entity)
            else:
                entity = existing
                entity.status = status
                entity.user_id = next_session_owner(
                    existing_owner=entity.user_id,
                    incoming_user_id=user_id,
                )
                if title is not None and not entity.title:
                    entity.title = title
                if context_patch:
                    entity.context = {**entity.context, **context_patch}

            await session.commit()
            await session.refresh(entity)
            return _session_record_from_orm(entity)

    async def list_sessions(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        user_id: str | None = None,
        project_id: str | None = None,
    ) -> list[SessionRecord]:
        """Return the most recently updated sessions (optionally scoped to user/project)."""
        async with self._session_factory() as session:
            stmt = (
                select(SessionORM)
                .where(SessionORM.status != "archived")
                .order_by(SessionORM.updated_at.desc())
                .offset(offset)
                .limit(limit)
            )
            if user_id is not None:
                stmt = stmt.where(SessionORM.user_id == user_id)
            if project_id is not None:
                stmt = stmt.where(SessionORM.project_id == project_id)
            result = await session.execute(stmt)
            return [_session_record_from_orm(row) for row in result.scalars().all()]

    async def list_thread_ids(
        self,
        *,
        user_id: str,
        limit: int = MAX_CLEAR_THREADS,
    ) -> list[str]:
        """Thread ids owned by ``user_id`` — archived rows included on purpose.

        "Clear my memory" must reach a thread that was archived after the user wrote
        to it: its memory rows are still owned by ``thread:<id>``. The batch cap keeps
        one approval from becoming an unbounded scan; a user above it is an ops signal
        (``MemoryClearService`` reports ``threads_truncated``), not a silent partial clear.
        """
        uid = user_id.strip()
        if not uid:
            return []
        safe_limit = max(1, min(limit, MAX_CLEAR_THREADS))
        async with self._session_factory() as session:
            result = await session.execute(
                select(SessionORM.thread_id)
                .where(SessionORM.user_id == uid)
                .order_by(SessionORM.updated_at.desc())
                .limit(safe_limit)
            )
            return [str(row) for row in result.scalars().all()]

    async def set_project_id(
        self,
        *,
        thread_id: str,
        project_id: str | None,
    ) -> SessionRecord:
        """Pin or unpin a session to a project id string."""
        async with self._session_factory() as session:
            entity = await self._get_orm_by_thread_id(thread_id=thread_id, session=session)
            if entity is None:
                msg = f"Session '{thread_id}' not found"
                raise LookupError(msg)
            entity.project_id = project_id
            await session.commit()
            await session.refresh(entity)
            return _session_record_from_orm(entity)

    async def set_title(self, *, thread_id: str, title: str) -> SessionRecord:
        """Overwrite the session title (user rename)."""
        async with self._session_factory() as session:
            entity = await self._get_orm_by_thread_id(thread_id=thread_id, session=session)
            if entity is None:
                msg = f"Session '{thread_id}' not found"
                raise LookupError(msg)
            entity.title = title
            await session.commit()
            await session.refresh(entity)
            return _session_record_from_orm(entity)

    async def set_status(self, *, thread_id: str, status: str) -> SessionRecord:
        """Update session lifecycle status."""
        async with self._session_factory() as session:
            entity = await self._get_orm_by_thread_id(thread_id=thread_id, session=session)
            if entity is None:
                msg = f"Session '{thread_id}' not found"
                raise LookupError(msg)
            entity.status = status
            await session.commit()
            await session.refresh(entity)
            return _session_record_from_orm(entity)

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        """Find a session by its stable thread identifier."""
        entity = await self._get_orm_by_thread_id(thread_id=thread_id)
        return _session_record_from_orm(entity) if entity is not None else None

    async def _get_orm_by_thread_id(
        self,
        *,
        thread_id: str,
        session: AsyncSession | None = None,
    ) -> SessionORM | None:
        """Возвращает ORM сессию по thread_id."""
        if session is not None:
            result = await session.execute(select(SessionORM).where(SessionORM.thread_id == thread_id))
            return result.scalar_one_or_none()

        async with self._session_factory() as owned_session:
            result = await owned_session.execute(select(SessionORM).where(SessionORM.thread_id == thread_id))
            return result.scalar_one_or_none()


class McpToolCallRepository:
    """Persistence operations for `McpToolCallORM`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_call(
        self,
        *,
        conversation_id: str,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
        content: list[dict[str, object]],
        is_error: bool,
        event: str,
        user_id: str | None = None,
    ) -> McpToolCallORM:
        """Persist a single MCP tool call and link it to a known session when possible."""
        async with self._session_factory() as session:
            session_id = await self._resolve_session_id(session=session, thread_id=conversation_id)
            entity = McpToolCallORM(
                conversation_id=conversation_id,
                session_id=session_id,
                server_name=server_name,
                tool_name=tool_name,
                arguments=arguments,
                content=content,
                is_error=is_error,
                event=event,
                user_id=user_id,
            )
            session.add(entity)
            await session.commit()
            await session.refresh(entity)
            return entity

    async def list_by_thread_id(
        self,
        *,
        thread_id: str,
        limit: int = 100,
        offset: int = 0,
        event: str | None = None,
        is_error: bool | None = None,
        server_name: str | None = None,
        include_archived: bool = False,
    ) -> list[McpToolCallORM]:
        """Return MCP tool calls linked to a session or matching its conversation ID."""
        async with self._session_factory() as session:
            session_id = await self._resolve_session_id(session=session, thread_id=thread_id)
            filters = [McpToolCallORM.conversation_id == thread_id]
            if session_id is not None:
                filters.append(McpToolCallORM.session_id == session_id)

            query = select(McpToolCallORM).where(or_(*filters))
            if event is not None:
                query = query.where(McpToolCallORM.event == event)
            if is_error is not None:
                query = query.where(McpToolCallORM.is_error == is_error)
            if server_name is not None:
                query = query.where(McpToolCallORM.server_name == server_name)
            if not include_archived:
                query = query.where(McpToolCallORM.archived_at.is_(None))

            result = await session.execute(query.order_by(McpToolCallORM.created_at.desc()).offset(offset).limit(limit))
            return list(result.scalars().all())

    async def purge_archived_older_than(
        self,
        *,
        older_than: datetime,
        dry_run: bool = True,
        batch_size: int | None = None,
    ) -> int:
        """
        Physically delete archived MCP tool calls older than the given cutoff.

        By default this method performs a dry-run and only returns the number
        of candidate rows. Set `dry_run=False` to execute the delete.
        """
        async with self._session_factory() as session:
            candidate_query = (
                select(McpToolCallORM.id)
                .where(McpToolCallORM.archived_at.is_not(None))
                .where(McpToolCallORM.archived_at < older_than)
                .order_by(McpToolCallORM.archived_at.asc())
            )
            if batch_size is not None:
                candidate_query = candidate_query.limit(batch_size)

            candidate_ids = list((await session.execute(candidate_query)).scalars().all())
            if dry_run or not candidate_ids:
                return len(candidate_ids)

            await session.execute(delete(McpToolCallORM).where(McpToolCallORM.id.in_(candidate_ids)))
            await session.commit()
            return len(candidate_ids)

    async def archive_older_than(
        self,
        *,
        older_than: datetime,
        dry_run: bool = True,
        batch_size: int | None = None,
        event: str | None = None,
        is_error: bool | None = None,
        server_name: str | None = None,
    ) -> int:
        """
        Soft-archive MCP tool calls older than the given cutoff.

        Only non-archived rows are considered. By default this method performs
        a dry-run and only returns the number of candidate rows.
        """
        async with self._session_factory() as session:
            candidate_query = (
                select(McpToolCallORM.id)
                .where(McpToolCallORM.archived_at.is_(None))
                .where(McpToolCallORM.created_at < older_than)
                .order_by(McpToolCallORM.created_at.asc())
            )
            if event is not None:
                candidate_query = candidate_query.where(McpToolCallORM.event == event)
            if is_error is not None:
                candidate_query = candidate_query.where(McpToolCallORM.is_error == is_error)
            if server_name is not None:
                candidate_query = candidate_query.where(McpToolCallORM.server_name == server_name)
            if batch_size is not None:
                candidate_query = candidate_query.limit(batch_size)

            candidate_ids = list((await session.execute(candidate_query)).scalars().all())
            if dry_run or not candidate_ids:
                return len(candidate_ids)

            await session.execute(
                update(McpToolCallORM).where(McpToolCallORM.id.in_(candidate_ids)).values(archived_at=datetime.now(UTC))
            )
            await session.commit()
            return len(candidate_ids)

    async def retention_report(self, *, purge_older_than: datetime) -> dict[str, int]:
        """Return retention counters for active, archived, and purge-eligible rows."""
        async with self._session_factory() as session:
            active = await session.scalar(
                select(func.count()).select_from(McpToolCallORM).where(McpToolCallORM.archived_at.is_(None))
            )
            archived = await session.scalar(
                select(func.count()).select_from(McpToolCallORM).where(McpToolCallORM.archived_at.is_not(None))
            )
            purge_candidates = await session.scalar(
                select(func.count())
                .select_from(McpToolCallORM)
                .where(McpToolCallORM.archived_at.is_not(None))
                .where(McpToolCallORM.archived_at < purge_older_than)
            )

            return {
                "active": int(active or 0),
                "archived": int(archived or 0),
                "purge_candidates": int(purge_candidates or 0),
            }

    async def _resolve_session_id(
        self,
        *,
        session: AsyncSession,
        thread_id: str,
    ) -> UUID | None:
        """Resolve optional `SessionORM.id` by thread ID for hard-link persistence."""
        result = await session.execute(select(SessionORM.id).where(SessionORM.thread_id == thread_id))
        return result.scalar_one_or_none()
