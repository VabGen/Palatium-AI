# tests/integration/test_skill_optouts_postgres.py

"""Postgres integration: per-user skill opt-outs round-trip and RLS isolation (060).

The table stores only *exceptions* — the default is "installed", so a fresh user needs no
row. The tests prove the two things the Skills surface depends on:

* remove → restore is a round trip, and repeating either call is a no-op;
* the row is invisible and undeletable from another user's scope, because the policy is
  forced. Reading a foreign row would make "Добавлено" lie for whoever shares the cluster.
"""

# ruff: noqa: S608 — the only SQL construction is static DDL plus a password generated from
# `secrets.token_urlsafe`; no user input reaches the statement.

from __future__ import annotations

import secrets

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.database.skill_optout_repository import (
    PostgresSkillWorkspaceRepository,
)
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

_DELETE_SQL = "DELETE FROM palatium_ai.skill_optouts WHERE user_id = :u AND skill_name = :s"
_COUNT_SQL = "SELECT count(*) FROM palatium_ai.skill_optouts WHERE user_id = :u AND skill_name = :s"
_COUNT_WITHOUT_OWNER_SQL = "SELECT count(*) FROM palatium_ai.skill_optouts WHERE skill_name = :s"

_APP_ROLE = "palatium_app"

_APP_ROLE_DDL = f"""
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_ROLE}') THEN
    CREATE ROLE {_APP_ROLE} NOSUPERUSER NOCREATEDB NOCREATEROLE
      NOINHERIT NOBYPASSRLS NOREPLICATION;
  ELSE
    ALTER ROLE {_APP_ROLE} NOSUPERUSER NOBYPASSRLS;
  END IF;
END
$$;
"""

_APP_GRANT_DDL = (
    f"GRANT USAGE ON SCHEMA palatium_ai TO {_APP_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON palatium_ai.skill_optouts TO {_APP_ROLE}",
)


pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]


def _is_disposable_url(database_url: str) -> bool:
    """The guard's predicate applied to the URL the test will actually connect with."""
    url = make_url(database_url)
    return url.host == DISPOSABLE_HOST and url.port == DISPOSABLE_PORT and is_disposable_database_name(url.database or "")


def _refuse_a_working_database(database_url: str) -> None:
    """Skip unless ``DATABASE_URL`` is the guard's disposable target."""
    if _is_disposable_url(database_url):
        return
    pytest.skip(
        f"[rls-role] observing RLS needs a non-bypass role on the disposable cluster "
        f"({DISPOSABLE_HOST}:{DISPOSABLE_PORT}, database *_disposable). Run: "
        "uv run python scripts/db_target_guard.py && "
        "uv run pytest tests/integration/test_skill_optouts_postgres.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str) -> str | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql))).scalar_one()
    return None if value is None else str(value)


async def _count(factory: async_sessionmaker[AsyncSession], user_id: str, skill: str) -> int:
    """Row count read back under the row's own scope: RLS is the only filter beyond this one."""
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        return int(await session.scalar(text(_COUNT_SQL), {"u": user_id, "s": skill}) or 0)


async def _delete_rows(factory: async_sessionmaker[AsyncSession], user_id: str, skill: str) -> None:
    """Cleanup through the same RLS scope the row was written under."""
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(text(_DELETE_SQL), {"u": user_id, "s": skill})
        await session.commit()


@pytest_asyncio.fixture()
async def app_factory(requires_database: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions as ``palatium_app`` — the role the RLS policy is defined for."""
    _refuse_a_working_database(requires_database)
    url = make_url(requires_database)
    admin_engine = create_async_engine(url)
    if await _scalar(admin_engine, "SELECT current_setting('is_superuser')") != "on":
        await admin_engine.dispose()
        pytest.fail("the disposable admin connection must be a superuser: the migrations step ran as it")

    password = secrets.token_urlsafe(32)
    async with admin_engine.begin() as connection:
        await connection.execute(text(_APP_ROLE_DDL))
        for grant in _APP_GRANT_DDL:
            await connection.execute(text(grant))
        await connection.execute(text(f"ALTER ROLE {_APP_ROLE} WITH LOGIN PASSWORD '{password}'"))

    app_engine = create_async_engine(url.set(username=_APP_ROLE, password=password))
    try:
        yield async_sessionmaker(app_engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await app_engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(text(f"ALTER ROLE {_APP_ROLE} NOLOGIN"))
        await admin_engine.dispose()


async def test_remove_and_restore_are_idempotent(app_factory: async_sessionmaker[AsyncSession]) -> None:
    repository = PostgresSkillWorkspaceRepository(app_factory)
    user_id = f"skill-user-{uuid4().hex[:12]}"
    skill = "meeting-minutes"
    try:
        assert await repository.disabled_names(user_id=user_id) == frozenset()

        await repository.set_disabled(user_id=user_id, org_id="org-1", name=skill, disabled=True)
        await repository.set_disabled(user_id=user_id, org_id="org-1", name=skill, disabled=True)
        # A repeat remove must not create a second row (composite PK + ON CONFLICT).
        assert await repository.disabled_names(user_id=user_id) == frozenset({skill})
        assert await _count(app_factory, user_id, skill) == 1

        # The prompt path only knows the user; an org switch must not resurrect the skill.
        assert await repository.disabled_names(user_id=user_id, org_id="another-org") == frozenset({skill})

        await repository.set_disabled(user_id=user_id, name=skill, disabled=False)
        await repository.set_disabled(user_id=user_id, name=skill, disabled=False)
        assert await repository.disabled_names(user_id=user_id) == frozenset()
        assert await _count(app_factory, user_id, skill) == 0
    finally:
        await _delete_rows(app_factory, user_id, skill)


async def test_an_unsafe_name_never_reaches_the_database(app_factory: async_sessionmaker[AsyncSession]) -> None:
    repository = PostgresSkillWorkspaceRepository(app_factory)
    user_id = f"skill-user-{uuid4().hex[:12]}"

    with pytest.raises(ValueError, match="unsafe skill name"):
        await repository.set_disabled(user_id=user_id, name="../etc/passwd", disabled=True)

    assert await repository.disabled_names(user_id=user_id) == frozenset()


async def test_the_app_role_is_neither_superuser_nor_bypassing_rls(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with app_factory() as session:
        role = (await session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert role.rolsuper is False, "the isolation check is vacuous on a superuser connection"
    assert role.rolbypassrls is False, "the isolation check is vacuous when RLS is bypassed"


async def test_a_foreign_scope_cannot_read_or_delete_the_row(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresSkillWorkspaceRepository(app_factory)
    owner_id = f"skill-owner-{uuid4().hex[:12]}"
    other_id = f"skill-other-{uuid4().hex[:12]}"
    skill = "academic-writing"
    try:
        await repository.set_disabled(user_id=owner_id, org_id="org-1", name=skill, disabled=True)
        assert await repository.disabled_names(user_id=owner_id) == frozenset({skill})

        # 1) The explicit predicate already filters by user; the interesting reads follow.
        assert await repository.disabled_names(user_id=other_id) == frozenset()

        # 2) A foreign scope must not see the row even without a user_id filter: FORCE RLS.
        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            visible = await session.scalar(text(_COUNT_WITHOUT_OWNER_SQL), {"s": skill})
        assert visible == 0, "RLS is not enforced: another user's opt-out is visible"

        # 3) Nor may a foreign scope delete it.
        await repository.set_disabled(user_id=other_id, name=skill, disabled=False)
        assert await _count(app_factory, owner_id, skill) == 1, "a foreign restore deleted the owner's row"
    finally:
        await _delete_rows(app_factory, owner_id, skill)
        await _delete_rows(app_factory, other_id, skill)
