# tests/integration/test_memory_postgres_verified_ceiling.py

"""The 365-day ceiling is SQL semantics — only a real Postgres can prove it (060 / 075).

``put`` extends a verified row's deadline with ``GREATEST(old, new)`` and computes the
incoming deadline from ``now``, so an often re-saved fact never expires. The ceiling bounds
that: one verification period lasts at most ``memory_verified_max_days`` from its anchor
(the last *explicit* human confirmation, falling back to ``created_at``). These tests pin
what the database actually stores:

* the anchor is stamped and survives a plain re-save (the year cannot restart itself);
* a re-save past the ceiling demotes the row to ``inferred`` — the fact stays readable for
  the re-confirmation window, it just stops shaping the user's ask (I22);
* an explicit confirmation starts a new period;
* ``created_at`` is never rewritten by the upsert (the anchor's fallback must be stable).

Run through the guard, against the throwaway cluster:

    uv run python scripts/db_target_guard.py && \\
      DATABASE_URL=postgresql+asyncpg://postgres:test@127.0.0.1:55432/palatium_disposable \\
      uv run pytest tests/integration/test_memory_postgres_verified_ceiling.py -q
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.types import MEMORY_VERIFIED_ANCHOR_KEY, resolve_memory_trust
from palatium_ai.infrastructure.database.models.memory_entry import MemoryEntryORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

_DEADLINE_SLACK = timedelta(minutes=2)


def _row(
    user_id: str,
    key: str,
    *,
    text: str,
    age_days: int,
    expires_at: datetime,
    trust: str | None = None,
    memory_type: str = "fact",
) -> MemoryEntryORM:
    created_at = datetime.now(UTC) - timedelta(days=age_days)
    value: dict[str, object] = {"kind": memory_type, "text": text, "confidence": 0.9}
    if trust is not None:
        value["trust"] = trust
    return MemoryEntryORM(
        user_id=user_id,
        namespace=f"user/{user_id}",
        entry_key=key,
        memory_type=memory_type,
        value=value,
        search_text=text,
        importance=0.9,
        contains_pii=False,
        expires_at=expires_at,
        created_at=created_at,
        updated_at=created_at,
    )


async def _seed(session_factory: async_sessionmaker[AsyncSession], user_id: str, row: MemoryEntryORM) -> None:
    async with session_factory() as session:
        await set_rls_user_scope(session, user_id)
        session.add(row)
        await session.commit()


async def _reload(session_factory: async_sessionmaker[AsyncSession], user_id: str, key: str) -> MemoryEntryORM:
    async with session_factory() as session:
        await set_rls_user_scope(session, user_id)
        result = await session.execute(select(MemoryEntryORM).where(MemoryEntryORM.entry_key == key))
        return result.scalar_one()


async def _purge(engine: AsyncEngine, user_id: str) -> None:
    async with AsyncSession(engine) as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(delete(MemoryEntryORM).where(MemoryEntryORM.user_id == user_id))
        await session.commit()


@pytest.mark.asyncio()
async def test_created_at_is_never_rewritten_by_an_upsert(requires_database: str) -> None:
    """The ceiling's fallback anchor is ``created_at``; an upsert must not move it."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"ceiling-{uuid4().hex[:12]}"
    seed = _row(user_id, "fact", text="Prefers tables", age_days=30, expires_at=datetime.now(UTC) + timedelta(days=1))

    try:
        await _seed(session_factory, user_id, seed)
        created_at = seed.created_at

        await port.put(
            namespace=("user", user_id), key="fact", value={"kind": "fact", "text": "Prefers tables (v2)", "confidence": 0.9}
        )
        await port.put(
            namespace=("user", user_id),
            key="fact",
            value={"kind": "fact", "text": "Prefers tables (v3)", "confidence": 0.9, "trust": "verified"},
        )

        row = await _reload(session_factory, user_id, "fact")
        assert row.created_at == created_at, "an upsert moved created_at, so the fallback anchor is not stable"
        assert str(row.value.get("text", "")).endswith("(v3)")
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_a_verified_resave_past_the_ceiling_is_demoted_with_the_short_clock(requires_database: str) -> None:
    """A row older than the ceiling cannot stay ``verified`` — it becomes a guess, not a fact."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"ceiling-{uuid4().hex[:12]}"
    deadline = datetime.now(UTC) + timedelta(days=1)
    # 400 days old, verified, no anchor: the legacy shape the ceiling must still catch.
    seed = _row(user_id, "preference", text="Prefers tables", age_days=400, expires_at=deadline, trust="verified")

    try:
        await _seed(session_factory, user_id, seed)
        before = agent_metrics.memory_verified_ceiling_count()

        await port.put(
            namespace=("user", user_id),
            key="preference",
            value={"kind": "preference", "text": "Prefers tables still", "confidence": 0.9, "trust": "verified"},
        )

        row = await _reload(session_factory, user_id, "preference")
        assert resolve_memory_trust(row.value) == "inferred", "a 400-day-old verified row stayed verified"
        assert "still" in str(row.value.get("text", "")), "the write itself must land"
        assert MEMORY_VERIFIED_ANCHOR_KEY in row.value, "the period anchor must be recorded for the next confirmation"
        assert row.expires_at is not None
        # The short re-confirmation window, not the medium one the write asked for.
        assert row.expires_at <= datetime.now(UTC) + timedelta(days=7) + _DEADLINE_SLACK
        assert agent_metrics.memory_verified_ceiling_count() == before + 1
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_an_explicit_confirmation_starts_a_new_period(requires_database: str) -> None:
    """Only a human «да, актуально» may reset the year — a plain re-save must not."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"ceiling-{uuid4().hex[:12]}"
    deadline = datetime.now(UTC) + timedelta(days=1)
    seed = _row(user_id, "preference", text="Prefers tables", age_days=400, expires_at=deadline, trust="verified")

    try:
        await _seed(session_factory, user_id, seed)
        floor = datetime.now(UTC) - _DEADLINE_SLACK

        await port.put(
            namespace=("user", user_id),
            key="preference",
            value={
                "kind": "preference",
                "text": "Prefers tables",
                "confidence": 0.9,
                "trust": "verified",
                "explicit_write": True,
            },
        )

        row = await _reload(session_factory, user_id, "preference")
        assert resolve_memory_trust(row.value) == "verified", "a human confirmation must restart the period"
        assert row.expires_at is not None
        assert row.expires_at > floor + timedelta(days=7), "the row kept the short inferred clock"
        anchor = datetime.fromisoformat(str(row.value[MEMORY_VERIFIED_ANCHOR_KEY]))
        assert anchor >= floor, "the period anchor was not moved to the confirmation instant"
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_the_ceiling_caps_the_sliding_window_without_demoting(requires_database: str) -> None:
    """Inside the period the window still slides — it just cannot slide past the ceiling."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"ceiling-{uuid4().hex[:12]}"
    deadline = datetime.now(UTC) + timedelta(days=1)
    # Episode TTL is 365 days, the same as the default ceiling: the write would ask for
    # ``now + 365``; the ceiling from a 300-day-old row is only ~65 days away.
    seed = _row(
        user_id,
        "episode",
        text="Sprint retro",
        age_days=300,
        expires_at=deadline,
        trust="verified",
        memory_type="episode",
    )

    try:
        await _seed(session_factory, user_id, seed)
        ceiling = seed.created_at + timedelta(days=365)

        await port.put(
            namespace=("user", user_id),
            key="episode",
            value={"kind": "episode", "text": "Sprint retro (updated)", "confidence": 0.9, "trust": "verified"},
        )

        row = await _reload(session_factory, user_id, "episode")
        assert resolve_memory_trust(row.value) == "verified", "the row is inside its period and must stay verified"
        assert row.expires_at is not None
        assert row.expires_at > deadline, "the verified window must still slide"
        assert row.expires_at <= ceiling + _DEADLINE_SLACK, "the sliding window went past the absolute ceiling"
    finally:
        await _purge(engine, user_id)
        await engine.dispose()
