# src/palatium_ai/infrastructure/memory/residual_thread_report.py

"""Postgres implementation of the residual-thread-row count (P1-1 follow-up).

One aggregate query against ``memory.residual_thread_row_count()``, which is
``SECURITY DEFINER``: it counts across tenants under ``FORCE ROW LEVEL SECURITY``, so it
needs no ``palatium.user_id`` binding and the only thing leaving the database is a
``bigint``.

What it measures, and what it deliberately does not do
------------------------------------------------------
A "residual" row is owned by ``thread:<id>`` while no ``palatium_ai.sessions`` row names
that thread. Option (a) of the Clear-Memories fix resolves personal thread buckets through
``sessions``, so such a row is unreachable by any owner-scoped read and cannot be erased by
the owner's clear — only by retention (``expires_at``). The question this report answers is
*does that residue exist at all, and how big is it*: it is a measurement, never a delete.
Deleting here would repeat the original bug in the other direction (guessing ownership from
a string prefix instead of a session record).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

__all__ = ["PostgresResidualThreadPort"]

_COUNT_SQL = text("SELECT memory.residual_thread_row_count()")


class PostgresResidualThreadPort:
    """Read the aggregate count created by migration ``r9t0u1v2w3x4``."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def count_rows(self) -> int:
        """Return the number of thread-owned rows with no ``sessions`` row."""
        async with self._session_factory() as session:
            result = await session.execute(_COUNT_SQL)
            return max(0, int(result.scalar_one()))
