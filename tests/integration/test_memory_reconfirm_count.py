# tests/integration/test_memory_reconfirm_count.py

"""The re-confirmation count is SQL semantics — a fake session proves nothing.

``memory.verified_reconfirm_due_count`` answers one question for the retention job: how many
verified facts reach their 365-day ceiling within the lead window? The rules it must encode:

* only ``trust=verified`` counts — a legacy row without the axis is ``inferred`` (ADR 0008),
  and a guess has no confirmation period to renew;
* the anchor is ``value->>'verified_at'``, falling back to ``created_at``; garbage in the
  anchor must fall back (earlier), never raise and never silently trust longer;
* a row already past its ceiling is counted (``lead_days=0`` finds exactly those);
* thread-scoped rows (``thread:*``) are not a person's confirmed facts;
* a non-zero count below ``p_min_cohort`` comes back as ``NULL``, never as a small number
  (k-anonymity: on a two-user install "1 fact is due" names one person).

The function is ``SECURITY DEFINER`` and returns a ``bigint`` or ``NULL``: these tests also
prove it can count across tenants while returning nothing tenant-specific.

Run through the guard, against the throwaway cluster:

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_memory_reconfirm_count.py -q
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.infrastructure.database.models.memory_entry import MemoryEntryORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.memory.reconfirm_report import PostgresVerifiedReconfirmPort

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]

_CEILING_DAYS = 365
_LEAD_DAYS = 30


def _row(user_id: str, key: str, *, age_days: int, trust: str | None, anchor: str | None = None) -> MemoryEntryORM:
    created_at = datetime.now(UTC) - timedelta(days=age_days)
    value: dict[str, object] = {"kind": "fact", "text": f"fact {key}", "confidence": 0.9}
    if trust is not None:
        value["trust"] = trust
    if anchor is not None:
        value["verified_at"] = anchor
    return MemoryEntryORM(
        user_id=user_id,
        namespace=f"user/{user_id}",
        entry_key=key,
        memory_type="fact",
        value=value,
        search_text=f"fact {key}",
        importance=0.9,
        contains_pii=False,
        expires_at=datetime.now(UTC) + timedelta(days=1),
        created_at=created_at,
        updated_at=created_at,
    )


async def _seed(session_factory: async_sessionmaker[AsyncSession], user_id: str, row: MemoryEntryORM) -> None:
    async with session_factory() as session:
        await set_rls_user_scope(session, user_id)
        session.add(row)
        await session.commit()


async def _purge(engine: AsyncEngine, user_id: str) -> None:
    async with AsyncSession(engine) as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(delete(MemoryEntryORM).where(MemoryEntryORM.user_id == user_id))
        await session.commit()


@pytest.mark.asyncio()
async def test_only_verified_facts_near_their_ceiling_are_counted(requires_database: str) -> None:
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"reconfirm-{uuid4().hex[:12]}"
    thread_scope = f"thread:{uuid4().hex[:12]}"
    base = PostgresVerifiedReconfirmPort(session_factory)

    cases: tuple[tuple[str, MemoryEntryORM, str | None], ...] = (
        # 340 days old → ceiling in 25 days → inside a 30-day lead window.
        ("near", _row(user_id, "near", age_days=340, trust="verified"), user_id),
        # 300 days old → ceiling in 65 days → outside the lead window.
        ("far", _row(user_id, "far", age_days=300, trust="verified"), user_id),
        # Already past the ceiling: still verified in storage until someone re-saves it.
        ("past", _row(user_id, "past", age_days=400, trust="verified"), user_id),
        # Unreadable anchor falls back to created_at — earlier, never later.
        ("garbage", _row(user_id, "garbage", age_days=350, trust="verified", anchor="not-a-date"), user_id),
        # A guess has no confirmation period to renew.
        ("inferred", _row(user_id, "inferred", age_days=400, trust=None), user_id),
        # Thread-scoped memory is not a person's confirmed fact.
        ("thread", _row(thread_scope, "thread-fact", age_days=400, trust="verified"), thread_scope),
    )

    before = await base.count_due(max_days=_CEILING_DAYS, lead_days=_LEAD_DAYS, min_cohort=1)
    try:
        for _, row, owner in cases:
            await _seed(session_factory, owner, row)

        due_in_window = await base.count_due(max_days=_CEILING_DAYS, lead_days=_LEAD_DAYS, min_cohort=1)
        overdue_only = await base.count_due(max_days=_CEILING_DAYS, lead_days=0, min_cohort=1)
    finally:
        for _, _, owner in cases:
            await _purge(engine, owner)
        await engine.dispose()

    assert due_in_window - before == 3, "near + past + garbage-anchor must count; far/inferred/thread must not"
    assert overdue_only - before == 1, "lead_days=0 must find only the row already past its ceiling"


@pytest.mark.asyncio()
async def test_a_small_cohort_is_withheld_not_published(requires_database: str) -> None:
    """The count is cross-tenant: a tiny one is suppressed instead of naming a person.

    The floor is set relative to the *global* count so the test is deterministic on any
    database size: ``floor = before + 1`` makes the global count strictly below the floor,
    and ``floor = before`` puts it exactly at the boundary (not suppressed).
    """
    engine = create_async_engine(requires_database)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user_id = f"reconfirm-{uuid4().hex[:12]}"
    base = PostgresVerifiedReconfirmPort(session_factory)
    row = _row(user_id, "near-k", age_days=340, trust="verified")

    before = await base.count_due(max_days=_CEILING_DAYS, lead_days=_LEAD_DAYS, min_cohort=1)
    try:
        await _seed(session_factory, user_id, row)
        withheld = await base.count_due(
            max_days=_CEILING_DAYS,
            lead_days=_LEAD_DAYS,
            min_cohort=before + 2,
        )
        at_boundary = await base.count_due(
            max_days=_CEILING_DAYS,
            lead_days=_LEAD_DAYS,
            min_cohort=max(1, before),
        )
    finally:
        await _purge(engine, user_id)
        await engine.dispose()

    assert withheld is None, "a non-zero count below the floor must be NULL, never a number"
    assert at_boundary == before + 1, "a count at or above the floor is published as-is"
