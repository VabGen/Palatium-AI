# tests/integration/test_connector_secrets_postgres.py

"""Postgres integration: шифротексты токенов и изоляция пользователей (ADR-0043 S4.1).

Токен — ключ от чужого ящика. Здесь проверяется не «репозиторий умеет INSERT», а то, что
``palatium_ai.connector_secrets`` не отдаёт чужой секрет ни через явный ``WHERE``, ни в
обход него:

* ``FORCE RLS`` скрывает строку даже от запроса, забывшего предикат (fail-closed при
  незаданном ``palatium.user_id``);
* чужой скоуп не обновит и не удалит секрет, а ``WITH CHECK`` не даст вставить строку,
  помеченную другим владельцем;
* повторный вход перезаписывает ту же строку, а не плодит «какой токен действующий»;
* ``key_version`` — закрытый снизу словарь: строка без версии ключа нечитаема при ротации.

Запуск — только по одноразовому кластеру::

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_connector_secrets_postgres.py -q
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
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.infrastructure.database.connector_secret_repository import PostgresConnectorSecretRepository
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = [pytest.mark.integration(), pytest.mark.asyncio()]

_APP_ROLE = "palatium_app"
_REF = "connector:gmail"

#: A query that deliberately forgets ``user_id``: what RLS has to catch.
_COUNT_ANY_SECRET_SQL = "SELECT count(*) FROM palatium_ai.connector_secrets WHERE secret_ref = :ref"

_INSERT_SQL = """
INSERT INTO palatium_ai.connector_secrets (user_id, secret_ref, ciphertext, key_version)
VALUES (:user_id, :secret_ref, :ciphertext, :key_version)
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
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON palatium_ai.connector_secrets TO {_APP_ROLE}",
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
        "[rls-role] observing RLS needs a non-bypass role on the disposable cluster "
        f"({DISPOSABLE_HOST}:{DISPOSABLE_PORT}, database *_disposable). Run: "
        "uv run python scripts/db_target_guard.py && "
        "uv run pytest tests/integration/test_connector_secrets_postgres.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str) -> str | None:
    async with engine.connect() as connection:
        value = (await connection.execute(text(sql))).scalar_one()
    return None if value is None else str(value)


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
        await session.execute(text("DELETE FROM palatium_ai.connector_secrets WHERE user_id = :u"), {"u": user_id})
        await session.commit()


async def test_a_secret_reads_back_only_for_its_owner(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresConnectorSecretRepository(app_factory)
    owner_id = f"secret-owner-{uuid4().hex[:12]}"
    other_id = f"secret-other-{uuid4().hex[:12]}"
    try:
        await repository.put_secret(user_id=owner_id, secret_ref=_REF, sealed="v1.aa.bb")

        assert await repository.get_secret(user_id=owner_id, secret_ref=_REF) == "v1.aa.bb"
        assert await repository.get_secret(user_id=other_id, secret_ref=_REF) is None
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_a_repeated_sign_in_overwrites_the_same_row(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Два токена одного коннектора — неоднозначность «какой действующий»."""
    repository = PostgresConnectorSecretRepository(app_factory)
    user_id = f"secret-owner-{uuid4().hex[:12]}"
    try:
        await repository.put_secret(user_id=user_id, secret_ref=_REF, sealed="v1.old.old")
        await repository.put_secret(user_id=user_id, secret_ref=_REF, sealed="v1.new.new")

        assert await repository.get_secret(user_id=user_id, secret_ref=_REF) == "v1.new.new"
        async with app_factory() as session:
            await set_rls_user_scope(session, user_id)
            rows = await session.scalar(
                text("SELECT count(*) FROM palatium_ai.connector_secrets WHERE user_id = :u"), {"u": user_id}
            )
        assert rows == 1
    finally:
        await _cleanup(app_factory, user_id)


async def test_force_rls_hides_the_row_even_without_a_user_predicate(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresConnectorSecretRepository(app_factory)
    owner_id = f"secret-owner-{uuid4().hex[:12]}"
    other_id = f"secret-other-{uuid4().hex[:12]}"
    probe = f"connector:probe-{uuid4().hex[:12]}"
    try:
        await repository.put_secret(user_id=owner_id, secret_ref=probe, sealed="v1.aa.bb")

        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            visible = await session.scalar(text(_COUNT_ANY_SECRET_SQL), {"ref": probe})
        assert visible == 0, "RLS is not enforced: another user's ciphertext is visible"

        async with app_factory() as session:
            unscoped = await session.execute(text("SELECT current_setting('palatium.user_id', true)"))
        assert (unscoped.scalar_one() or "") == "", "the scope must be transaction-local, not leaked into the pool"
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_a_foreign_scope_cannot_update_or_delete_the_secret(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresConnectorSecretRepository(app_factory)
    owner_id = f"secret-owner-{uuid4().hex[:12]}"
    other_id = f"secret-other-{uuid4().hex[:12]}"
    try:
        await repository.put_secret(user_id=owner_id, secret_ref=_REF, sealed="v1.aa.bb")

        async with app_factory() as session:
            await set_rls_user_scope(session, other_id)
            updated = await session.execute(text("UPDATE palatium_ai.connector_secrets SET ciphertext = 'v1.stolen.stolen'"))
            deleted = await session.execute(
                text("DELETE FROM palatium_ai.connector_secrets WHERE secret_ref = :ref"), {"ref": _REF}
            )
            await session.commit()
        assert int(getattr(updated, "rowcount", 0) or 0) == 0, "a foreign scope must not update the secret"
        assert int(getattr(deleted, "rowcount", 0) or 0) == 0, "a foreign scope must not delete the secret"
        assert await repository.get_secret(user_id=owner_id, secret_ref=_REF) == "v1.aa.bb"
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_with_check_refuses_a_row_stamped_with_another_owner(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A bug that writes the wrong owner must fail the insert, not plant a foreign row."""
    owner_id = f"secret-owner-{uuid4().hex[:12]}"
    other_id = f"secret-other-{uuid4().hex[:12]}"
    try:
        async with app_factory() as session:
            await set_rls_user_scope(session, owner_id)
            with pytest.raises(DBAPIError, match="row-level security"):
                await session.execute(
                    text(_INSERT_SQL),
                    {"user_id": other_id, "secret_ref": "connector:drive", "ciphertext": "v1.aa.bb", "key_version": 1},
                )
            await session.rollback()

        repository = PostgresConnectorSecretRepository(app_factory)
        assert await repository.get_secret(user_id=owner_id, secret_ref="connector:drive") is None
        assert await repository.get_secret(user_id=other_id, secret_ref="connector:drive") is None
    finally:
        await _cleanup(app_factory, owner_id)
        await _cleanup(app_factory, other_id)


async def test_the_key_version_has_a_closed_floor(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    """``key_version=0`` нельзя прочитать ни одним ключом — такой строки не должно быть."""
    user_id = f"secret-owner-{uuid4().hex[:12]}"
    try:
        async with app_factory() as session:
            await set_rls_user_scope(session, user_id)
            with pytest.raises(DBAPIError, match="ck_connector_secrets_key_version"):
                await session.execute(
                    text(_INSERT_SQL),
                    {"user_id": user_id, "secret_ref": _REF, "ciphertext": "v1.aa.bb", "key_version": 0},
                )
            await session.rollback()
    finally:
        await _cleanup(app_factory, user_id)


async def test_delete_reports_whether_the_secret_existed(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = PostgresConnectorSecretRepository(app_factory)
    user_id = f"secret-owner-{uuid4().hex[:12]}"
    try:
        await repository.put_secret(user_id=user_id, secret_ref=_REF, sealed="v1.aa.bb")

        assert await repository.delete_secret(user_id=user_id, secret_ref=_REF) is True
        assert await repository.delete_secret(user_id=user_id, secret_ref=_REF) is False
        assert await repository.get_secret(user_id=user_id, secret_ref=_REF) is None
    finally:
        await _cleanup(app_factory, user_id)


async def test_the_app_role_is_neither_superuser_nor_bypassing_rls(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with app_factory() as session:
        role = (await session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert role.rolsuper is False, "the isolation check is vacuous on a superuser connection"
    assert role.rolbypassrls is False, "the isolation check is vacuous when RLS is bypassed"
