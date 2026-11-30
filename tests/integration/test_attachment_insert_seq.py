# tests/integration/test_attachment_insert_seq.py

"""Insertion order is assigned by Postgres, not by the ORM — only a real DB proves it.

``list_for_thread`` promises "newest first" and the resolver's third sort key is the
position in that list (SPEC-002 §12 п.3). ``created_at`` ties for two files uploaded in the
same second, so the tie-break is ``insert_seq``: a database-assigned counter whose
``nextval`` default is created by migration ``p6q7r8s9t0u1``.

What these tests pin and a fake session cannot:

* two rows with an identical ``created_at`` come back later-inserted-first, so the card does
  not depend on a UUID;
* the value is filled by the DB (the ORM sends no column), so two app replicas cannot
  disagree about which file is newer;
* an ordinary status update does not renumber the row — the order is not a mutable field.

Run through the guard, against the throwaway cluster:

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_attachment_insert_seq.py -q
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.infrastructure.database.attachment_repository import PostgresAttachmentRepository
from palatium_ai.infrastructure.database.models.attachment import AttachmentORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

_SHARED_INSTANT = datetime.now(UTC) - timedelta(minutes=5)


def _row(user_id: str, thread_id: str, filename: str, *, created_at: datetime) -> AttachmentORM:
    return AttachmentORM(
        user_id=user_id,
        thread_id=thread_id,
        filename=filename,
        mime_type="application/pdf",
        size_bytes=1,
        blob_key=f"attachments/{uuid4().hex}",
        mode="attach",
        status="ready",
        contains_pii=False,
        created_at=created_at,
        updated_at=created_at,
    )


async def _seed(session_factory: async_sessionmaker[AsyncSession], user_id: str, row: AttachmentORM) -> None:
    async with session_factory() as session:
        await set_rls_user_scope(session, user_id)
        session.add(row)
        await session.commit()


async def _reload(session_factory: async_sessionmaker[AsyncSession], user_id: str, filename: str) -> AttachmentORM:
    async with session_factory() as session:
        await set_rls_user_scope(session, user_id)
        result = await session.execute(select(AttachmentORM).where(AttachmentORM.filename == filename))
        return result.scalar_one()


async def _purge(engine: AsyncEngine, user_id: str) -> None:
    async with AsyncSession(engine) as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(delete(AttachmentORM).where(AttachmentORM.user_id == user_id))
        await session.commit()


@pytest.mark.asyncio()
async def test_same_second_rows_come_back_later_inserted_first(requires_database: str) -> None:
    """The tie-break is insertion order, not a UUIDv4 that could put the older file first."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"seq-{uuid4().hex[:12]}"
    thread_id = f"thread-{uuid4().hex[:12]}"
    older = _row(user_id, thread_id, "older.pdf", created_at=_SHARED_INSTANT)
    newer = _row(user_id, thread_id, "newer.pdf", created_at=_SHARED_INSTANT)

    try:
        await _seed(session_factory, user_id, older)
        await _seed(session_factory, user_id, newer)

        stored_older = await _reload(session_factory, user_id, "older.pdf")
        stored_newer = await _reload(session_factory, user_id, "newer.pdf")
        assert stored_newer.insert_seq > stored_older.insert_seq, "the later insert must get the higher counter"

        listed = await PostgresAttachmentRepository(session_factory).list_for_thread(thread_id, user_id=user_id)
        assert [item.filename for item in listed] == ["newer.pdf", "older.pdf"]
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_the_orm_never_sends_the_column_so_the_database_assigns_it(requires_database: str) -> None:
    """A Python-side default would let two replicas disagree; the value must be server-side."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"seq-{uuid4().hex[:12]}"
    row = _row(user_id, f"thread-{uuid4().hex[:12]}", "single.pdf", created_at=_SHARED_INSTANT)

    try:
        await _seed(session_factory, user_id, row)
        stored = await _reload(session_factory, user_id, "single.pdf")
        assert stored.insert_seq >= 1
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_a_status_update_does_not_renumber_the_row(requires_database: str) -> None:
    """Order is not a mutable field: sealing/serving a file must not move it in the card."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"seq-{uuid4().hex[:12]}"
    row = _row(user_id, f"thread-{uuid4().hex[:12]}", "mutable.pdf", created_at=_SHARED_INSTANT)

    try:
        await _seed(session_factory, user_id, row)
        before = await _reload(session_factory, user_id, "mutable.pdf")

        async with session_factory() as session:
            await set_rls_user_scope(session, user_id)
            stored = await session.get(AttachmentORM, before.id)
            assert stored is not None
            stored.status = "indexed"
            await session.commit()

        after = await _reload(session_factory, user_id, "mutable.pdf")
        assert after.insert_seq == before.insert_seq
    finally:
        await _purge(engine, user_id)
        await engine.dispose()
