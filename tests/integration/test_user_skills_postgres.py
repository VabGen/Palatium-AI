# tests/integration/test_user_skills_postgres.py

"""Postgres integration: user-authored skills round-trip and RLS isolation (stage 3b).

A user skill is private: it is a row under the owner's ``palatium.user_id`` scope, and the
policy is forced. These tests prove the three things the Skills surface depends on:

* saving twice replaces the body instead of duplicating the row;
* the row is readable back exactly as it was written (the agent reads the same bytes);
* a foreign scope can neither read nor delete it, even with a query that forgets the
  predicate.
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

from palatium_ai.domain.skills.user_skill import UserSkillRecord
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.database.user_skill_repository import PostgresUserSkillRepository
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

_COUNT_WITHOUT_OWNER_SQL = "SELECT count(*) FROM palatium_ai.user_skills WHERE name = :n"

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
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON palatium_ai.user_skills TO {_APP_ROLE}",
)

_SKILL_MD = """---
name: equity-memo
description: Write an equity memo in our house style
version: 0.1.0
category: documents
---
# Equity memo

Read `reference.md` first.
"""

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
        "uv run pytest tests/integration/test_user_skills_postgres.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str) -> str | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql))).scalar_one()
    return None if value is None else str(value)


def _record(user_id: str, *, body: str = _SKILL_MD, reference: str = "## source\nMargin up.\n") -> UserSkillRecord:
    return UserSkillRecord(
        user_id=user_id,
        org_id="org-1",
        name="equity-memo",
        description="Write an equity memo in our house style",
        version="0.1.0",
        category="documents",
        skill_md=body,
        reference_md=reference,
    )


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


async def _cleanup(factory: async_sessionmaker[AsyncSession], user_id: str) -> None:
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(text("DELETE FROM palatium_ai.user_skills WHERE user_id = :u"), {"u": user_id})
        await session.commit()


async def test_save_is_an_upsert_and_reads_back_verbatim(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresUserSkillRepository(app_factory)
    user_id = f"skill-user-{uuid4().hex[:12]}"
    try:
        saved = await repository.upsert_skill(record=_record(user_id))
        assert saved.name == "equity-memo"
        assert saved.skill_md == _SKILL_MD

        edited = _SKILL_MD.replace("Read `reference.md` first.", "Read it twice.")
        await repository.upsert_skill(record=_record(user_id, body=edited))

        rows = await repository.list_skills(user_id=user_id)
        assert len(rows) == 1, "the composite key must make a re-save an update"
        assert rows[0].skill_md == edited
        assert rows[0].reference_md == "## source\nMargin up.\n"
        assert rows[0].category == "documents"

        fetched = await repository.get_skill(user_id=user_id, name="equity-memo")
        assert fetched is not None
        assert fetched.skill_md == edited

        assert await repository.delete_skill(user_id=user_id, name="equity-memo") is True
        assert await repository.delete_skill(user_id=user_id, name="equity-memo") is False
        assert await repository.list_skills(user_id=user_id) == ()
    finally:
        await _cleanup(app_factory, user_id)


async def test_an_unsafe_name_never_reaches_the_database(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresUserSkillRepository(app_factory)
    user_id = f"skill-user-{uuid4().hex[:12]}"

    with pytest.raises(ValueError, match="unsafe skill name"):
        await repository.get_skill(user_id=user_id, name="../etc/passwd")

    assert await repository.list_skills(user_id=user_id) == ()


async def test_a_foreign_scope_cannot_read_or_delete_the_row(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresUserSkillRepository(app_factory)
    owner_id = f"skill-owner-{uuid4().hex[:12]}"
    other_id = f"skill-other-{uuid4().hex[:12]}"
    try:
        await repository.upsert_skill(record=_record(owner_id))
        assert await repository.get_skill(user_id=owner_id, name="equity-memo") is not None

        assert await repository.get_skill(user_id=other_id, name="equity-memo") is None
        assert await repository.list_skills(user_id=other_id) == ()

        # Even without the user_id predicate, FORCE RLS hides the row from another scope.
        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            visible = await session.scalar(text(_COUNT_WITHOUT_OWNER_SQL), {"n": "equity-memo"})
        assert visible == 0, "RLS is not enforced: another user's skill is visible"

        # Nor may a foreign scope delete it.
        assert await repository.delete_skill(user_id=other_id, name="equity-memo") is False
        assert await repository.get_skill(user_id=owner_id, name="equity-memo") is not None
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_the_app_role_is_neither_superuser_nor_bypassing_rls(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with app_factory() as session:
        role = (await session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert role.rolsuper is False, "the isolation check is vacuous on a superuser connection"
    assert role.rolbypassrls is False, "the isolation check is vacuous when RLS is bypassed"
