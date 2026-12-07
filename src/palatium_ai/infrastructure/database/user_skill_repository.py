# src/palatium_ai/infrastructure/database/user_skill_repository.py

"""Postgres UserSkillStorePort with FORCE RLS binding (stage 3b of the Skills surface)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from palatium_ai.domain.skills.frontmatter import is_safe_skill_name
from palatium_ai.domain.skills.types import SkillCategory
from palatium_ai.domain.skills.user_skill import UserSkillRecord
from palatium_ai.infrastructure.database.models import UserSkillORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _to_record(row: UserSkillORM) -> UserSkillRecord:
    """ORM row → domain record; ``category`` is the frontmatter's closed vocabulary."""
    category = cast("SkillCategory | None", _clean(row.category) or None)
    return UserSkillRecord(
        user_id=row.user_id,
        org_id=row.org_id or "",
        name=row.name,
        description=row.description or "",
        version=row.version or "0.0.0",
        category=category,
        skill_md=row.skill_md,
        reference_md=row.reference_md or "",
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class PostgresUserSkillRepository:
    """SQLAlchemy adapter implementing ``UserSkillStorePort``.

    Every statement runs under the owner's ``palatium.user_id`` scope, so the policy is a
    second line of defence behind the explicit ``user_id`` predicate — a repository bug
    still cannot read another tenant's skill.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_skills(self, *, user_id: str) -> tuple[UserSkillRecord, ...]:
        uid = self._scope(user_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            rows = (
                (await session.execute(select(UserSkillORM).where(UserSkillORM.user_id == uid).order_by(UserSkillORM.name)))
                .scalars()
                .all()
            )
            return tuple(_to_record(row) for row in rows)

    async def get_skill(self, *, user_id: str, name: str) -> UserSkillRecord | None:
        uid = self._scope(user_id)
        safe = self._skill_name(name)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            row = await session.scalar(select(UserSkillORM).where(UserSkillORM.user_id == uid, UserSkillORM.name == safe))
            return None if row is None else _to_record(row)

    async def upsert_skill(self, *, record: UserSkillRecord) -> UserSkillRecord:
        uid = self._scope(record.user_id)
        skill = self._skill_name(record.name)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            statement = pg_insert(UserSkillORM).values(
                user_id=uid,
                name=skill,
                org_id=_clean(record.org_id),
                description=record.description,
                version=record.version,
                category=cast("str | None", record.category),
                skill_md=record.skill_md,
                reference_md=record.reference_md,
            )
            # Re-saving the same skill replaces the body: the user's own edit is the new
            # truth, and a second row would make ``skill_reference`` nondeterministic.
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["user_id", "name"],
                    set_={
                        "org_id": statement.excluded.org_id,
                        "description": statement.excluded.description,
                        "version": statement.excluded.version,
                        "category": statement.excluded.category,
                        "skill_md": statement.excluded.skill_md,
                        "reference_md": statement.excluded.reference_md,
                        "updated_at": text("TIMEZONE('utc', now())"),
                    },
                )
            )
            # Read back inside the *same* transaction: the RLS scope is transaction-local
            # (``set_config(..., true)``), so a read after commit would run unscoped and
            # the policy would hide the row this statement just wrote.
            row = await session.scalar(select(UserSkillORM).where(UserSkillORM.user_id == uid, UserSkillORM.name == skill))
            await session.commit()
        if row is None:  # pragma: no cover - the upsert just wrote it in this session
            msg = f"user skill {skill!r} vanished after upsert"
            raise RuntimeError(msg)
        return _to_record(row)

    async def delete_skill(self, *, user_id: str, name: str) -> bool:
        uid = self._scope(user_id)
        safe = self._skill_name(name)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(delete(UserSkillORM).where(UserSkillORM.user_id == uid, UserSkillORM.name == safe))
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0) > 0

    @staticmethod
    def _scope(user_id: str) -> str:
        uid = _clean(user_id)
        if not uid:
            msg = "user skill scope requires non-empty user_id"
            raise ValueError(msg)
        return uid

    @staticmethod
    def _skill_name(name: str) -> str:
        skill = name.strip()
        if not is_safe_skill_name(skill):
            msg = f"unsafe skill name: {name!r}"
            raise ValueError(msg)
        return skill
