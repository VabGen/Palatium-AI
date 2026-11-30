# tests/integration/test_message_feedback_postgres.py

"""Postgres integration: message_feedback upsert / clear / RLS isolation (060).

Two layers, on purpose:

* the round-trip proves the *repository* semantics the UI relies on — one row per
  (user, message), a second click toggling the same rating ends as ``clear`` (the client
  sends ``clear``), and a switch to the other rating is an update, not a second row;
* the isolation half runs as ``palatium_app`` — ``NOSUPERUSER NOBYPASSRLS`` — because under
  ``postgres`` the policy is not applied at all. The role is *created* here rather than asked
  for, and ``pg_roles`` is read back inside the test, so it cannot pass on a superuser
  connection. It covers both directions: a foreign scope cannot read the row, and its
  ``clear`` cannot delete it.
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

from palatium_ai.application.services.feedback_service import FeedbackService
from palatium_ai.infrastructure.database.message_feedback_repository import PostgresMessageFeedbackRepository
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

# Literal SQL on purpose: the schema is fixed, and an f-string (``S608``) would make the
# statement look injectable even though the only "variable" is a module constant.
_DELETE_SQL = "DELETE FROM palatium_ai.message_feedback WHERE user_id = :u AND message_id = :m"
_COUNT_SQL = "SELECT count(*) FROM palatium_ai.message_feedback WHERE user_id = :u AND message_id = :m"
_COUNT_WITHOUT_OWNER_SQL = "SELECT count(*) FROM palatium_ai.message_feedback WHERE message_id = :m"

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

#: One statement per entry: asyncpg prepares each execute, and a prepared statement may not
#: carry two commands ("cannot insert multiple commands into a prepared statement").
_APP_GRANT_DDL = (
    f"GRANT USAGE ON SCHEMA palatium_ai TO {_APP_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON palatium_ai.message_feedback TO {_APP_ROLE}",
)


pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]


def _is_disposable_url(database_url: str) -> bool:
    """The guard's predicate applied to the URL the test will actually connect with."""
    url = make_url(database_url)
    return url.host == DISPOSABLE_HOST and url.port == DISPOSABLE_PORT and is_disposable_database_name(url.database or "")


def _refuse_a_working_database(database_url: str) -> None:
    """Skip unless ``DATABASE_URL`` is the guard's disposable target.

    The tag stays ``[rls-role]`` because the role is what the test needs; *creating* it is
    what needs a disposable cluster. Any other database would gain a LOGIN and rows it never
    had, so a tunnel or the compose cluster on ``localhost:5434`` stops here before a single
    connection is opened.
    """
    if _is_disposable_url(database_url):
        return
    pytest.skip(
        "[rls-role] observing RLS needs a non-bypass role, and creating one (a LOGIN role plus "
        f"rows) is allowed only on the disposable cluster ({DISPOSABLE_HOST}:{DISPOSABLE_PORT}, "
        "database *_disposable). Run: uv run python scripts/db_target_guard.py && "
        "uv run pytest tests/integration/test_message_feedback_postgres.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str) -> str | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql))).scalar_one()
    return None if value is None else str(value)


async def _delete_rows(factory: async_sessionmaker[AsyncSession], user_id: str, message_id: str) -> None:
    """Cleanup through the same RLS scope the row was written under."""
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(
            text(_DELETE_SQL),
            {"u": user_id, "m": message_id},
        )
        await session.commit()


async def _count(factory: async_sessionmaker[AsyncSession], user_id: str, message_id: str) -> int:
    """Row count read back under the row's own scope: RLS is the only filter beyond this one."""
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        return int(await session.scalar(text(_COUNT_SQL), {"u": user_id, "m": message_id}) or 0)


@pytest_asyncio.fixture()
async def app_factory(requires_database: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions as ``palatium_app`` — the role the RLS policy is defined for.

    A non-superuser admin is **not** a skip: the disposable job's DSN is ``postgres``, the
    same role the migrations step ran as, so a missing superuser means the job is broken.
    The password is generated from a URL-safe alphabet: never logged, never in a report.
    """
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


async def test_message_feedback_upsert_toggle_and_clear(requires_database: str) -> None:
    engine = create_async_engine(requires_database)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    service = FeedbackService(PostgresMessageFeedbackRepository(factory))
    user_id = f"fb-user-{uuid4().hex[:12]}"
    message_id = f"fb-msg-{uuid4().hex}"
    try:
        stored = await service.submit(
            user_id=user_id,
            message_id=message_id,
            action="like",
            thread_id="fb-thread",
            org_id="fb-org",
        )
        assert stored.status == "stored"
        assert stored.feedback is not None
        assert stored.feedback.rating == "like"

        # Double click on the same rating must not create a second row.
        again = await service.submit(user_id=user_id, message_id=message_id, action="like")
        assert again.status == "stored"
        async with factory() as session:
            await set_rls_user_scope(session, user_id)
            rows = await session.scalar(
                text(_COUNT_SQL),
                {"u": user_id, "m": message_id},
            )
        assert rows == 1

        switched = await service.submit(user_id=user_id, message_id=message_id, action="dislike")
        assert switched.feedback is not None
        assert switched.feedback.rating == "dislike"

        # The client sends ``clear`` when the active rating is clicked again.
        cleared = await service.submit(user_id=user_id, message_id=message_id, action="clear")
        assert cleared.status == "cleared"
        assert cleared.feedback is None
        async with factory() as session:
            await set_rls_user_scope(session, user_id)
            rows = await session.scalar(
                text(_COUNT_SQL),
                {"u": user_id, "m": message_id},
            )
        assert rows == 0
    finally:
        await _delete_rows(factory, user_id, message_id)
        await engine.dispose()


async def test_the_app_role_is_neither_superuser_nor_bypassing_rls(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The precondition is asserted here, by ``pg_roles``, not assumed by the fixture's name.

    Without this the isolation test below would be vacuous on a superuser connection: the
    policy is not applied to a superuser, so "another user sees nothing" would say nothing
    about RLS.
    """
    async with app_factory() as session:
        role = (await session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert role.rolsuper is False, "the isolation check is vacuous on a superuser connection"
    assert role.rolbypassrls is False, "the isolation check is vacuous when RLS is bypassed"


async def test_round_trip_clear_and_a_foreign_scope_under_the_app_role(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Upsert, a repeat click, a switch, ``clear`` — then isolation in both directions.

    Under ``postgres`` the policy is not applied at all, so the old test asserted a
    precondition and skipped in the ordinary job. Here the role *is* the assertion: if
    ``palatium_app`` could read or delete a foreign row, the un-predicated count would be 1.
    """
    repository = PostgresMessageFeedbackRepository(app_factory)
    service = FeedbackService(repository)
    owner_id = f"fb-owner-{uuid4().hex[:12]}"
    other_id = f"fb-other-{uuid4().hex[:12]}"
    message_id = f"fb-msg-{uuid4().hex}"
    try:
        stored = await service.submit(
            user_id=owner_id,
            message_id=message_id,
            action="like",
            thread_id="fb-thread",
            org_id="fb-org",
        )
        assert stored.status == "stored"
        assert stored.feedback is not None
        assert stored.feedback.rating == "like"

        # A repeat click on the same rating must not create a second row.
        again = await service.submit(user_id=owner_id, message_id=message_id, action="like")
        assert again.status == "stored"
        assert await _count(app_factory, owner_id, message_id) == 1, "a repeat click created a second row"

        switched = await service.submit(user_id=owner_id, message_id=message_id, action="dislike")
        assert switched.feedback is not None
        assert switched.feedback.rating == "dislike"
        assert await _count(app_factory, owner_id, message_id) == 1, "a switch is an update, not a second row"

        # The client sends ``clear`` when the active rating is clicked again.
        cleared = await service.submit(user_id=owner_id, message_id=message_id, action="clear")
        assert cleared.status == "cleared"
        assert cleared.feedback is None
        assert await _count(app_factory, owner_id, message_id) == 0, "clear must delete the row"

        # Re-create the row for the isolation half.
        restored = await service.submit(user_id=owner_id, message_id=message_id, action="dislike")
        assert restored.status == "stored"
        assert await repository.get(user_id=owner_id, message_id=message_id) is not None, (
            "the owner must still see its own row through RLS"
        )

        # 1) The explicit predicate already filters by user; the interesting reads follow.
        assert await repository.get(user_id=other_id, message_id=message_id) is None

        # 2) A foreign scope must not see the row even without a user_id filter: FORCE RLS.
        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            visible = await session.scalar(
                text(_COUNT_WITHOUT_OWNER_SQL),
                {"m": message_id},
            )
        assert visible == 0, "RLS is not enforced: another user's feedback row is visible"

        # 3) Nor may a foreign scope delete it: ``clear`` under another owner is a no-op.
        cleared_by_foreign = await repository.clear(user_id=other_id, message_id=message_id)
        assert cleared_by_foreign.status == "cleared"
        assert await _count(app_factory, owner_id, message_id) == 1, "a foreign clear deleted the owner's row"
    finally:
        await _delete_rows(app_factory, owner_id, message_id)
        await _delete_rows(app_factory, other_id, message_id)
