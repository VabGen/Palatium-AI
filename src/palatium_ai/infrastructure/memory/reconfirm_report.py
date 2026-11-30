# src/palatium_ai/infrastructure/memory/reconfirm_report.py

"""Postgres implementation of the re-confirmation count (ADR 0008 / memory-max-pro §16).

One aggregate query against ``memory.verified_reconfirm_due_count``, which is
``SECURITY DEFINER`` and therefore needs no ``palatium.user_id`` binding: the job counts
across tenants, and the function is written so that the only thing leaving the database is a
``bigint`` — or ``NULL`` when the number is below the k-anonymity floor, in which case the
count itself would name a person (memory-max-pro §18).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text

from palatium_ai.domain.policies.retention import VERIFIED_RECONFIRM_MIN_COHORT

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

__all__ = ["PostgresVerifiedReconfirmPort"]

_COUNT_SQL = text("SELECT memory.verified_reconfirm_due_count(:max_days, :lead_days, :min_cohort)")


class PostgresVerifiedReconfirmPort:
    """Read the aggregate count created by migration ``q7r8s9t0u1v2``."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def count_due(
        self,
        *,
        max_days: int,
        lead_days: int,
        min_cohort: int = VERIFIED_RECONFIRM_MIN_COHORT,
    ) -> int | None:
        """Return the count, or ``None`` when the database suppressed a small cohort."""
        async with self._session_factory() as session:
            result = await session.execute(
                _COUNT_SQL,
                {
                    "max_days": int(max_days),
                    "lead_days": int(lead_days),
                    "min_cohort": int(min_cohort),
                },
            )
            value = result.scalar_one()
        return None if value is None else max(0, int(value))
