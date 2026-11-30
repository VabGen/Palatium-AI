# tests/integration/test_memory_rls_tenant_isolation.py

"""RLS tenant isolation for ``PostgresMemoryPort`` — disposable cluster only.

Run it through the guard, against the throwaway database::

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_memory_rls_tenant_isolation.py -q

The test refuses any other ``DATABASE_URL`` on purpose: it creates a LOGIN for
``palatium_app`` and writes rows. It is not a "run it anywhere" test.

What is proved
--------------
``palatium.user_id`` is bound from the **namespace** (``resolve_user_id``), not from an
authenticated actor. So "scope A cannot read ``namespace=user/B``" cannot be expressed by
simply calling ``get(namespace=B)`` — the adapter would bind B and the read is legitimate.
The realistic failure is a *wrong predicate*: a query that forgets the ``user_id`` filter,
or a caller that names the wrong owner. The test therefore pins the session scope to A
(a deliberate application-layer bug) and calls every read/write path naming B. RLS is what
has to stop it.

Two directions are covered:

* a scoped session sees and mutates only its own rows (even when the SQL predicate is wrong);
* a session with no scope sees nothing (the policy's ``nullif(...) IS NOT NULL`` half), and
  ``WITH CHECK`` refuses an insert stamped with another owner.
"""

# ruff: noqa: S608 — this file's only SQL construction is static DDL plus a password
# generated from `secrets.token_urlsafe` (no user input reaches the statement).

from __future__ import annotations

import secrets

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
import pytest_asyncio

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.infrastructure.database.rls import set_rls_user_scope
from palatium_ai.infrastructure.memory import postgres_memory_port
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort, encode_namespace
from scripts.db_target_guard import DISPOSABLE_HOST, DISPOSABLE_PORT, is_disposable_database_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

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

#: One statement per entry: asyncpg prepares each execute, and a prepared statement may
#: not carry two commands ("cannot insert multiple commands into a prepared statement").
_GRANT_DDL = (
    f"GRANT USAGE ON SCHEMA memory TO {_APP_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA memory TO {_APP_ROLE}",
)

_INSERT_SQL = text(
    """
    INSERT INTO memory.entries
        (id, user_id, namespace, entry_key, memory_type, value, search_text,
         importance, contains_pii, access_frequency, created_at, updated_at)
    VALUES
        (gen_random_uuid(), :user_id, :namespace, :entry_key, 'fact', '{}'::jsonb, '',
         0, false, 0, now(), now())
    """
)

_TABLE_PRESENT = "SELECT to_regclass('memory.entries')"
_POLICY_PRESENT = (
    "SELECT count(*) FROM pg_policies "
    "WHERE schemaname = 'memory' AND tablename = 'entries' "
    "AND policyname = 'memory_entries_user_isolation'"
)
_ROW_COUNT = "SELECT count(*) FROM memory.entries WHERE user_id = :user_id"


@dataclass(frozen=True, slots=True)
class _RlsStack:
    admin_engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    user_a: str
    user_b: str


def _is_disposable_url(database_url: str) -> bool:
    """The guard's predicate applied to the URL the test will actually connect with."""
    url = make_url(database_url)
    return url.host == DISPOSABLE_HOST and url.port == DISPOSABLE_PORT and is_disposable_database_name(url.database or "")


def _refuse_a_working_database(database_url: str) -> None:
    """Skip unless ``DATABASE_URL`` is the guard's disposable target.

    Same predicate as ``scripts/db_target_guard.py`` (imported, not copied): host, port
    and the ``_disposable`` database-name suffix. A tunnel or the compose database on
    ``localhost:5434`` fails here before a single connection is opened.
    """
    if _is_disposable_url(database_url):
        return
    pytest.skip(
        "[disposable-only] RLS isolation test creates a LOGIN role and rows; it runs only against the "
        f"disposable cluster ({DISPOSABLE_HOST}:{DISPOSABLE_PORT}, database *_disposable). "
        "Run: uv run python scripts/db_target_guard.py && "
        "uv run pytest tests/integration/test_memory_rls_tenant_isolation.py -q"
    )


async def _scalar(engine: AsyncEngine, sql: str, params: dict[str, Any] | None = None) -> Any:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params or {})).scalar_one()


async def _row_count(engine: AsyncEngine, user_id: str) -> int:
    return int(await _scalar(engine, _ROW_COUNT, {"user_id": user_id}))


@pytest_asyncio.fixture()
async def rls_stack(requires_database: str) -> AsyncIterator[_RlsStack]:
    """Migrated disposable DB + ``palatium_app`` LOGIN + one active row for A and B."""
    _refuse_a_working_database(requires_database)
    url = make_url(requires_database)
    admin_engine = create_async_engine(url)

    if await _scalar(admin_engine, "SELECT current_setting('is_superuser')") != "on":
        await admin_engine.dispose()
        pytest.skip("[rls-role] creating/altering palatium_app needs a superuser admin connection")
    if await _scalar(admin_engine, _TABLE_PRESENT) is None:
        await admin_engine.dispose()
        pytest.skip("[schema-unavailable] memory.entries is missing — run `alembic upgrade head` on the disposable DB first")
    if await _scalar(admin_engine, _POLICY_PRESENT) == 0:
        await admin_engine.dispose()
        pytest.fail("RLS policy memory_entries_user_isolation is missing (migration b3c4d5e6f7a8)")

    # A generated password from a URL-safe alphabet: never logged, never in a DSN in a report.
    password = secrets.token_urlsafe(32)
    async with admin_engine.begin() as connection:
        await connection.execute(text(_APP_ROLE_DDL))
        for grant in _GRANT_DDL:
            await connection.execute(text(grant))
        await connection.execute(text(f"ALTER ROLE {_APP_ROLE} WITH LOGIN PASSWORD '{password}'"))

    async with admin_engine.connect() as connection:
        role = (
            await connection.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :name"),
                {"name": _APP_ROLE},
            )
        ).one()
    assert role.rolsuper is False
    assert role.rolbypassrls is False

    app_engine = create_async_engine(url.set(username=_APP_ROLE, password=password))
    session_factory = async_sessionmaker(app_engine, class_=AsyncSession, expire_on_commit=False)
    port = PostgresMemoryPort(session_factory)

    user_a = f"rls-a-{uuid4().hex[:10]}"
    user_b = f"rls-b-{uuid4().hex[:10]}"
    await port.put(
        namespace=user_namespace(user_a),
        key="k-a",
        value={"text": "alpha deploy port 5432", "contains_pii": False, "confidence": 1.0},
    )
    await port.put(
        namespace=user_namespace(user_b),
        key="k-b",
        value={"text": "bravo deploy port 5433", "contains_pii": False, "confidence": 1.0},
    )

    try:
        yield _RlsStack(admin_engine=admin_engine, session_factory=session_factory, user_a=user_a, user_b=user_b)
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM memory.entries WHERE user_id = ANY(:user_ids)"),
                {"user_ids": [user_a, user_b]},
            )
            await connection.execute(text(f"ALTER ROLE {_APP_ROLE} NOLOGIN"))
        await app_engine.dispose()
        await admin_engine.dispose()


@pytest.mark.asyncio()
async def test_scope_a_cannot_read_or_mutate_scope_b_even_with_a_wrong_predicate(
    rls_stack: _RlsStack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = PostgresMemoryPort(rls_stack.session_factory)
    uid_a = rls_stack.user_a
    uid_b = rls_stack.user_b

    # A second B row, already past its deadline: without it the sweep assertion below
    # would be vacuous (a live row is not a sweep candidate under any scope).
    await port.put(
        namespace=user_namespace(uid_b),
        key="k-b-expired",
        value={"text": "bravo stale note", "contains_pii": False, "confidence": 1.0},
    )
    async with rls_stack.admin_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE memory.entries SET expires_at = now() - interval '1 day' "
                "WHERE user_id = :user_id AND entry_key = 'k-b-expired'"
            ),
            {"user_id": uid_b},
        )

    # ``getattr`` because mypy does not count an imported name as an explicit re-export of
    # the module; the attribute is the port's own binding, which is what has to be patched.
    real_bind = getattr(postgres_memory_port, "set_rls_user_scope")  # noqa: B009

    async def _pin_to_a(session: AsyncSession, _user_id: str) -> None:
        """Simulate the bug: every method binds A while the predicate names B."""
        await real_bind(session, uid_a)

    monkeypatch.setattr(postgres_memory_port, "set_rls_user_scope", _pin_to_a)

    assert await port.get(namespace=user_namespace(uid_b), key="k-b") is None
    assert await port.search(namespace=user_namespace(uid_b), query="bravo", limit=4) == []
    assert await port.list_entries(namespace=user_namespace(uid_b), limit=4) == []
    assert await port.forget(namespace=user_namespace(uid_b), key="k-b") is False
    assert await port.bump_access(namespace=user_namespace(uid_b), key="k-b") == 0
    assert await port.clear_namespace(user_id=uid_b) == 0
    assert await port.sweep_expired_for_user(user_id=uid_b) == 0

    # The wrong predicate did not merely return "no rows": B's state is untouched.
    assert await _row_count(rls_stack.admin_engine, uid_b) == 2
    assert (
        await _scalar(
            rls_stack.admin_engine,
            "SELECT access_frequency FROM memory.entries WHERE user_id = :user_id AND entry_key = 'k-b'",
            {"user_id": uid_b},
        )
        == 0
    )

    # Non-vacuity: with the real scope, the same sweep does delete the expired B row.
    monkeypatch.undo()
    assert await port.sweep_expired_for_user(user_id=uid_b) == 1
    assert await port.get(namespace=user_namespace(uid_b), key="k-b") is not None


@pytest.mark.asyncio()
async def test_without_a_scope_no_row_is_visible_and_cross_tenant_insert_is_refused(rls_stack: _RlsStack) -> None:
    uid_a = rls_stack.user_a
    uid_b = rls_stack.user_b

    # No set_config at all: the policy's `nullif(current_setting(...), '') IS NOT NULL`
    # half must make the table empty, not "everything".
    async with rls_stack.session_factory() as session:
        rows = (
            (
                await session.execute(
                    text("SELECT user_id FROM memory.entries"),
                )
            )
            .scalars()
            .all()
        )
    assert rows == []

    # WITH CHECK: writing a row stamped with another owner is refused by the database,
    # not by the adapter's predicate.
    async with rls_stack.session_factory() as session:
        await set_rls_user_scope(session, uid_a)
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(
                _INSERT_SQL,
                {
                    "user_id": uid_b,
                    "namespace": encode_namespace(user_namespace(uid_b)),
                    "entry_key": "cross-tenant",
                },
            )

    # Control: the same insert under the matching scope succeeds (so the failure above
    # is the policy, not a missing grant).
    async with rls_stack.session_factory() as session:
        await set_rls_user_scope(session, uid_a)
        await session.execute(
            _INSERT_SQL,
            {
                "user_id": uid_a,
                "namespace": encode_namespace(user_namespace(uid_a)),
                "entry_key": "own-row",
            },
        )
        await session.commit()

    assert await _row_count(rls_stack.admin_engine, uid_a) == 2
    assert await _row_count(rls_stack.admin_engine, uid_b) == 1


def test_the_guard_refuses_the_working_database() -> None:
    """The skip gate itself: a tunnel/working-DB URL must never reach a connection."""
    assert _is_disposable_url("postgresql+asyncpg://app@127.0.0.1:55432/palatium_disposable")
    assert not _is_disposable_url("postgresql+asyncpg://palatium:secret@localhost:5434/palatium")
    assert not _is_disposable_url("postgresql+asyncpg://app@127.0.0.1:55432/postgres")
    assert not _is_disposable_url("postgresql+asyncpg://app@db.internal:55432/palatium_disposable")
