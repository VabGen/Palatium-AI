# tests/integration/test_user_connections_postgres.py

"""Postgres integration: связи коннекторов и изоляция пользователей (ADR-0043 S4.0).

Связь коннектора — это разрешение доступа конкретного человека. Здесь проверяется, что
оно не перетекает между пользователями и что ``connected`` нельзя получить иначе, как
строкой в базе: в S4.0 такого пути в проде нет, поэтому строку пишет тест — под скоупом
владельца, как это сделает OAuth-обмен в S4.1.

Что доказано
------------
* ``connected`` читается только владельцем; второй пользователь не видит ни строки;
* запрос без предиката ``user_id`` под чужим скоупом возвращает 0 (FORCE RLS — вторая
  линия защиты за явным ``WHERE``);
* чужой скоуп не может обновить или удалить строку, и не может вставить строку,
  помеченную другим владельцем (``WITH CHECK``);
* ``status`` — закрытый словарь: CHECK не даёт записать выдуманное состояние;
* ``expires_at`` в прошлом читается как ``expired`` (срок жизни связи, не access token).

Запуск — только по одноразовому кластеру::

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_user_connections_postgres.py -q
"""

# ruff: noqa: S608 — the only SQL construction is static DDL plus a password generated from
# `secrets.token_urlsafe`; no user input reaches the statement.

from __future__ import annotations

import secrets

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.domain.integrations import effective_states
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.database.user_connection_repository import PostgresUserConnectionRepository
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]

_APP_ROLE = "palatium_app"

#: A query that deliberately forgets ``user_id``: what RLS has to catch.
_COUNT_ANY_PLUGIN_SQL = "SELECT count(*) FROM palatium_ai.user_connections WHERE plugin_id = :p"

_INSERT_SQL = """
INSERT INTO palatium_ai.user_connections
  (user_id, plugin_id, org_id, status, account_label, connected_at, expires_at, scopes, secret_ref, last_error)
VALUES
  (:user_id, :plugin_id, :org_id, :status, :account_label, :connected_at, :expires_at, :scopes, :secret_ref, :last_error)
"""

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
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON palatium_ai.user_connections TO {_APP_ROLE}",
)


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
        "uv run pytest tests/integration/test_user_connections_postgres.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str) -> str | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql))).scalar_one()
    return None if value is None else str(value)


async def _write_connection(
    factory: async_sessionmaker[AsyncSession],
    *,
    user_id: str,
    plugin_id: str = "gmail",
    status: str = "connected",
    expires_at: datetime | None = None,
    scope_user_id: str | None = None,
    account_label: str | None = None,
) -> None:
    """The only writer of ``connected`` in S4.0: a fixture, under the owner's scope.

    ``scope_user_id`` lets a test bind one owner and stamp another — the mistake RLS has
    to refuse (``WITH CHECK``), not silently accept.
    """
    scope = scope_user_id or user_id
    async with factory() as session:
        await set_rls_user_scope(session, scope)
        await session.execute(
            text(_INSERT_SQL),
            {
                "user_id": user_id,
                "plugin_id": plugin_id,
                "org_id": "org-1",
                "status": status,
                "account_label": account_label,
                "connected_at": datetime.now(UTC),
                "expires_at": expires_at,
                "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                "secret_ref": f"connector:{plugin_id}:{user_id}",
                "last_error": None,
            },
        )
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


async def _cleanup(factory: async_sessionmaker[AsyncSession], user_id: str) -> None:
    async with factory() as session:
        await set_rls_user_scope(session, user_id)
        await session.execute(text("DELETE FROM palatium_ai.user_connections WHERE user_id = :u"), {"u": user_id})
        await session.commit()


async def test_a_connected_link_reads_back_only_for_its_owner(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresUserConnectionRepository(app_factory)
    owner_id = f"connector-owner-{uuid4().hex[:12]}"
    other_id = f"connector-other-{uuid4().hex[:12]}"
    try:
        await _write_connection(app_factory, user_id=owner_id)

        rows = await repository.list_connections(user_id=owner_id)
        assert len(rows) == 1
        assert rows[0].plugin_id == "gmail"
        assert rows[0].status == "connected"
        assert rows[0].scopes == ("https://www.googleapis.com/auth/gmail.readonly",)
        assert rows[0].secret_ref == f"connector:gmail:{owner_id}"

        assert await repository.list_connections(user_id=other_id) == ()
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_force_rls_hides_the_row_even_without_the_user_predicate(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner_id = f"connector-owner-{uuid4().hex[:12]}"
    other_id = f"connector-other-{uuid4().hex[:12]}"
    probe = f"probe-{uuid4().hex[:12]}"
    try:
        await _write_connection(app_factory, user_id=owner_id, plugin_id=probe)

        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            visible = await session.scalar(text(_COUNT_ANY_PLUGIN_SQL), {"p": probe})
        assert visible == 0, "RLS is not enforced: another user's connector link is visible"

        async with app_factory() as session:
            unscoped = await session.execute(text("SELECT current_setting('palatium.user_id', true)"))
        assert (unscoped.scalar_one() or "") == "", "the scope must be transaction-local, not leaked into the pool"
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_a_foreign_scope_cannot_update_or_delete_the_link(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner_id = f"connector-owner-{uuid4().hex[:12]}"
    other_id = f"connector-other-{uuid4().hex[:12]}"
    try:
        await _write_connection(app_factory, user_id=owner_id)

        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            updated = await session.execute(
                text("UPDATE palatium_ai.user_connections SET status = 'expired' WHERE plugin_id = 'gmail'")
            )
            deleted = await session.execute(text("DELETE FROM palatium_ai.user_connections WHERE plugin_id = 'gmail'"))
            await session.commit()
        assert int(getattr(updated, "rowcount", 0) or 0) == 0, "a foreign scope must not update the link"
        assert int(getattr(deleted, "rowcount", 0) or 0) == 0, "a foreign scope must not delete the link"
        owner_rows = await PostgresUserConnectionRepository(app_factory).list_connections(user_id=owner_id)
        assert [row.status for row in owner_rows] == ["connected"]
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_with_check_refuses_a_row_stamped_with_another_owner(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A bug that writes the wrong owner must fail the insert, not plant a foreign row."""
    owner_id = f"connector-owner-{uuid4().hex[:12]}"
    other_id = f"connector-other-{uuid4().hex[:12]}"
    try:
        with pytest.raises(DBAPIError, match="row-level security"):
            await _write_connection(app_factory, user_id=other_id, plugin_id="drive", scope_user_id=owner_id)

        # The refused insert left nothing behind for either user.
        assert await PostgresUserConnectionRepository(app_factory).list_connections(user_id=other_id) == ()
        assert await PostgresUserConnectionRepository(app_factory).list_connections(user_id=owner_id) == ()
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_the_status_vocabulary_is_closed(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A typo like ``connected_`` must not become a fourth state the UI cannot render."""
    user_id = f"connector-owner-{uuid4().hex[:12]}"
    try:
        with pytest.raises(DBAPIError, match="ck_user_connections_status"):
            await _write_connection(app_factory, user_id=user_id, status="connected_")
    finally:
        await _cleanup(app_factory, user_id)


async def test_an_expired_link_reads_as_expired_not_as_a_live_one(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = f"connector-owner-{uuid4().hex[:12]}"
    try:
        await _write_connection(
            app_factory,
            user_id=user_id,
            expires_at=datetime.now(UTC) - timedelta(days=1),
        )

        rows = await PostgresUserConnectionRepository(app_factory).list_connections(user_id=user_id)
        states = effective_states(rows, now=datetime.now(UTC))

        assert dict(states) == {"gmail": "expired"}
    finally:
        await _cleanup(app_factory, user_id)


async def test_the_app_role_is_neither_superuser_nor_bypassing_rls(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with app_factory() as session:
        role = (await session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert role.rolsuper is False, "the isolation check is vacuous on a superuser connection"
    assert role.rolbypassrls is False, "the isolation check is vacuous when RLS is bypassed"


async def test_the_account_label_round_trips_and_expiry_keeps_the_row(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Подпись аккаунта читается витриной; ``expired`` — состояние строки, не её удаление.

    Строку не удаляем: человек уже проходил вход, и «Подключить» вместо «Переподключить»
    скрыло бы, что доступ сломался.
    """
    user_id = f"connector-owner-{uuid4().hex[:12]}"
    repository = PostgresUserConnectionRepository(app_factory)
    try:
        await _write_connection(app_factory, user_id=user_id, account_label="user@gmail.com")

        (row,) = await repository.list_connections(user_id=user_id)
        assert row.account_label == "user@gmail.com"
        assert row.last_error is None

        assert await repository.mark_expired(user_id=user_id, plugin_id="gmail", reason="refresh_rejected") is True

        (expired,) = await repository.list_connections(user_id=user_id)
        assert expired.status == "expired"
        assert expired.last_error == "refresh_rejected"
    finally:
        await _cleanup(app_factory, user_id)


async def test_expiring_a_foreign_link_changes_nothing(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """``mark_expired`` под чужим скоупом не находит строку: RLS, а не «повезло с WHERE»."""
    owner_id = f"connector-owner-{uuid4().hex[:12]}"
    other_id = f"connector-other-{uuid4().hex[:12]}"
    repository = PostgresUserConnectionRepository(app_factory)
    try:
        await _write_connection(app_factory, user_id=owner_id)

        assert await repository.mark_expired(user_id=other_id, plugin_id="gmail", reason="refresh_rejected") is False

        (row,) = await repository.list_connections(user_id=owner_id)
        assert row.status == "connected"
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)
