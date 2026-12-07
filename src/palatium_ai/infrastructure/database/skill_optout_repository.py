# src/palatium_ai/infrastructure/database/skill_optout_repository.py

"""Postgres SkillWorkspacePort with FORCE RLS binding (060)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from palatium_ai.domain.skills.frontmatter import is_safe_skill_name
from palatium_ai.infrastructure.database.models import SkillOptoutORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _clean(value: str | None) -> str:
    return (value or "").strip()


class PostgresSkillWorkspaceRepository:
    """SQLAlchemy adapter implementing ``SkillWorkspacePort``.

    Only *disabled* skills are stored: the default is "installed", so a fresh user needs
    no rows and the agent keeps the full shipped catalog.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def disabled_names(self, *, user_id: str, org_id: str | None = None) -> frozenset[str]:
        """Return the user's removed skills; empty when they removed nothing."""
        uid = _clean(user_id)
        if not uid:
            msg = "skill workspace scope requires non-empty user_id"
            raise ValueError(msg)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            # Scope is the *user*, not the org: the surfaces are "Пользовательские навыки"
            # and the prompt path only knows ``user_id``. Filtering by org here would let a
            # removed skill keep routing for anyone whose active org differs from the one
            # that recorded the removal. ``org_id`` is stored for provenance only.
            stmt = select(SkillOptoutORM.skill_name).where(SkillOptoutORM.user_id == uid)
            return frozenset((await session.execute(stmt)).scalars().all())

    async def set_disabled(
        self,
        *,
        user_id: str,
        org_id: str | None = None,
        name: str,
        disabled: bool,
    ) -> None:
        """Insert or delete the exception row; repeating the same call is a no-op."""
        uid = _clean(user_id)
        if not uid:
            msg = "skill workspace scope requires non-empty user_id"
            raise ValueError(msg)
        skill = name.strip()
        if not is_safe_skill_name(skill):
            msg = f"unsafe skill name: {name!r}"
            raise ValueError(msg)
        oid = _clean(org_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            if disabled:
                await session.execute(
                    pg_insert(SkillOptoutORM)
                    .values(user_id=uid, org_id=oid, skill_name=skill)
                    .on_conflict_do_nothing(index_elements=["user_id", "org_id", "skill_name"])
                )
            else:
                await session.execute(
                    delete(SkillOptoutORM).where(
                        SkillOptoutORM.user_id == uid,
                        SkillOptoutORM.skill_name == skill,
                    )
                )
            await session.commit()
