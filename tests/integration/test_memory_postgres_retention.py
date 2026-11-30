# tests/integration/test_memory_postgres_retention.py

"""Rewriting a memory row must not extend its life (060.8, ``020``).

``RetentionPolicy.memory_expires_at`` documents one contract: "PII clock = created_at only,
access does not extend PII". The upsert used to contradict it — a re-save recomputed
``expires_at`` from ``now``, so every write of an existing PII row pushed the deadline out by
a full window, and writing the row back without ``contains_pii`` reclassified it as medium
(different class, different window). Retention is delete-by-``expires_at``, so both paths
amount to a PII row that is never reclaimed.

This is SQL semantics (``ON CONFLICT DO UPDATE`` against the existing row), so it can only be
verified against a real Postgres: a fake session would assert the shape of a statement, not
what the database does with it (075).

The same conflict branch now also keeps ``trust`` monotone (ADR 0008): a ``verified`` row is
never demoted by a plain re-save or an ``inferred`` one, promotion still needs the explicit
axis, and a verified window can only grow. Four tests below pin those outcomes: the sliding
and short clocks, a blocked demotion (with its counter), and an explicit promotion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.types import resolve_memory_trust
from palatium_ai.domain.policies.retention import RetentionPolicy
from palatium_ai.infrastructure.database.models.memory_entry import MemoryEntryORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

# A row written weeks ago whose deadline is already one day away: any "recompute from now"
# path moves it visibly, so the assertion cannot pass by accident.
_SEEDED_AGE_DAYS = 30
_SEEDED_DEADLINE_DAYS = 1


def _seeded_row(
    user_id: str,
    key: str,
    *,
    text: str,
    contains_pii: bool,
    expires_at: datetime,
    trust: str | None = None,
) -> MemoryEntryORM:
    created_at = datetime.now(UTC) - timedelta(days=_SEEDED_AGE_DAYS)
    value: dict[str, object] = {"kind": "fact", "text": text, "contains_pii": contains_pii, "confidence": 0.9}
    if trust is not None:
        value["trust"] = trust
    return MemoryEntryORM(
        user_id=user_id,
        namespace=f"user/{user_id}",
        entry_key=key,
        memory_type="fact",
        value=value,
        search_text=text,
        importance=0.9,
        contains_pii=contains_pii,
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
async def test_pii_rewrite_does_not_extend_the_deadline_nor_clear_the_flag(requires_database: str) -> None:
    """PII row re-saved twice — once with the flag, once without — keeps deadline and class."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"retention-{uuid4().hex[:12]}"
    key = "ssn"
    deadline = datetime.now(UTC) + timedelta(days=_SEEDED_DEADLINE_DAYS)

    try:
        await _seed(
            session_factory, user_id, _seeded_row(user_id, key, text="SSN is 123-45-6789", contains_pii=True, expires_at=deadline)
        )

        # Same PII fact, restated: the value is refreshed, the deadline is not.
        await port.put(
            namespace=("user", user_id),
            key=key,
            value={"kind": "fact", "text": "SSN is 123-45-6789 (confirmed)", "contains_pii": True, "confidence": 0.95},
        )
        after_pii_write = await _reload(session_factory, user_id, key)
        assert after_pii_write.contains_pii is True
        assert after_pii_write.expires_at == deadline, "a re-save pushed the PII deadline out"
        assert str(after_pii_write.value.get("text", "")).endswith("(confirmed)"), "the value must still be updated"

        # The bypass attempt: write the same key without the PII flag.
        await port.put(
            namespace=("user", user_id),
            key=key,
            value={"kind": "fact", "text": "SSN is 123-45-6789 (again)", "confidence": 0.95},
        )
        after_plain_write = await _reload(session_factory, user_id, key)
        assert after_plain_write.contains_pii is True, "a plain re-save cleared contains_pii and escaped PII retention"
        assert after_plain_write.expires_at == deadline, "clearing the flag moved the row to a longer medium window"
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_verified_rewrite_slides_the_window(requires_database: str) -> None:
    """A human-confirmed fact is refreshed by activity; the window is policy's, not the seed's."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"retention-{uuid4().hex[:12]}"
    key = "preference"
    deadline = datetime.now(UTC) + timedelta(days=_SEEDED_DEADLINE_DAYS)

    try:
        await _seed(
            session_factory, user_id, _seeded_row(user_id, key, text="Prefers tables", contains_pii=False, expires_at=deadline)
        )
        written_floor = datetime.now(UTC)
        await port.put(
            namespace=("user", user_id),
            key=key,
            # ``verified`` is the axis that allows the window to slide (HITL-approved fact).
            value={"kind": "preference", "text": "Prefers tables for agendas", "confidence": 0.9, "trust": "verified"},
        )
        written_ceiling = datetime.now(UTC)
        row = await _reload(session_factory, user_id, key)
        window_days = RetentionPolicy.memory_ttl_days(memory_type="preference", contains_pii=False, trust="verified")
        assert row.contains_pii is False
        assert row.expires_at is not None
        assert resolve_memory_trust(row.value) == "verified", "an explicit verified write must stay verified"
        # GREATEST(old, new): never earlier than the seeded deadline...
        assert row.expires_at > deadline, "verified rows are supposed to slide with activity (060 medium window)"
        # ...and exactly one policy window from the write, compared with bounds rather than
        # to a single instant so the assert cannot flake on clock granularity.
        assert row.expires_at >= written_floor + timedelta(days=window_days)
        assert row.expires_at <= written_ceiling + timedelta(days=window_days)
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_inferred_rewrite_keeps_the_short_clock(requires_database: str) -> None:
    """An unconfirmed fact never buys more life: ``LEAST(old, new)`` leaves the deadline."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"retention-{uuid4().hex[:12]}"
    key = "preference"
    deadline = datetime.now(UTC) + timedelta(days=_SEEDED_DEADLINE_DAYS)

    try:
        await _seed(
            session_factory, user_id, _seeded_row(user_id, key, text="Prefers tables", contains_pii=False, expires_at=deadline)
        )
        await port.put(
            namespace=("user", user_id),
            key=key,
            value={"kind": "preference", "text": "Prefers tables for agendas", "confidence": 0.9, "trust": "inferred"},
        )
        row = await _reload(session_factory, user_id, key)
        assert resolve_memory_trust(row.value) == "inferred"
        # The exact LEAST(existing, incoming) outcome: the seeded instant, unchanged.
        assert row.expires_at == deadline, "an inferred re-save pushed the deadline out"
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_a_plain_resave_does_not_demote_a_verified_row(requires_database: str) -> None:
    """ADR 0008: the write lands, the provenance does not fall back to ``inferred``."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"retention-{uuid4().hex[:12]}"
    key = "preference"
    deadline = datetime.now(UTC) + timedelta(days=_SEEDED_DEADLINE_DAYS)

    try:
        await _seed(
            session_factory,
            user_id,
            _seeded_row(
                user_id,
                key,
                text="Prefers tables",
                contains_pii=False,
                expires_at=deadline,
                trust="verified",
            ),
        )
        before_blocked = agent_metrics.memory_trust_downgrade_blocked_count()
        # Same fact, re-saved by a path that carries no stamp at all (extract retry).
        await port.put(
            namespace=("user", user_id),
            key=key,
            value={"kind": "preference", "text": "Prefers tables for agendas", "confidence": 0.9},
        )
        row = await _reload(session_factory, user_id, key)
        assert resolve_memory_trust(row.value) == "verified", "a plain re-save demoted a human-confirmed fact"
        assert "agendas" in str(row.value.get("text", "")), "the write itself must land"
        assert row.expires_at is not None
        assert row.expires_at >= deadline, "a demoting re-save shortened a verified window"
        assert agent_metrics.memory_trust_downgrade_blocked_count() == before_blocked + 1
    finally:
        await _purge(engine, user_id)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_an_inferred_row_is_promoted_only_by_an_explicit_verified_write(requires_database: str) -> None:
    """``inferred → verified`` is allowed, but only with the explicit axis on the write."""
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)
    user_id = f"retention-{uuid4().hex[:12]}"
    key = "preference"
    deadline = datetime.now(UTC) + timedelta(days=_SEEDED_DEADLINE_DAYS)

    try:
        await _seed(
            session_factory,
            user_id,
            _seeded_row(user_id, key, text="Prefers tables", contains_pii=False, expires_at=deadline, trust="inferred"),
        )
        await port.put(
            namespace=("user", user_id),
            key=key,
            value={"kind": "preference", "text": "Prefers tables", "confidence": 0.9, "trust": "verified"},
        )
        row = await _reload(session_factory, user_id, key)
        assert resolve_memory_trust(row.value) == "verified"
        # Promotion moves the row onto the verified clock (medium window), not the short one.
        assert row.expires_at is not None
        assert row.expires_at > deadline
    finally:
        await _purge(engine, user_id)
        await engine.dispose()
