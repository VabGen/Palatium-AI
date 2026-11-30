# tests/support/database.py

"""Fail-closed database gating shared by the Postgres test suites (075).

``PALATIUM_REQUIRE_DB=1`` turns "no ``DATABASE_URL``" from a skip into a failure. A skipped
database test is indistinguishable from a passing one in the CI summary — which is exactly
how the Postgres extract queue went untested while every job stayed green. Jobs that own a
database set this flag, so a missing or mistyped URL is loud instead of silent.

One implementation, not one per suite: ``tests/integration`` (the SQL suite) and
``tests/perf`` (the pgvector latency eval) must agree on what "the job owns a database"
means, otherwise the second suite quietly restores the skip the first one removed.
``tests/eval`` reads the same flag for the same reason.

The same rule applies one level deeper (:func:`schema_query`): "the schema is not there"
may skip on a developer's machine and must fail in a job that owns the database. What it
must never do is swallow an arbitrary exception — a ``try: ... except Exception: skip``
turns a broken test into a green run with a tidy reason string, and that is the failure this
module exists to prevent.
"""

from __future__ import annotations

import contextlib
import os

from collections.abc import Iterator
from enum import Enum

import pytest

from sqlalchemy.exc import OperationalError, ProgrammingError

DATABASE_URL_ENV = "DATABASE_URL"
REQUIRE_DATABASE_ENV = "PALATIUM_REQUIRE_DB"

_TRUTHY = frozenset({"1", "true", "yes"})


def require_database_enabled() -> bool:
    """Whether the current job declares that it owns a database."""
    return os.environ.get(REQUIRE_DATABASE_ENV, "").strip().lower() in _TRUTHY


def database_url_or_skip(*, owner: str) -> str:
    """Return ``DATABASE_URL``, or skip/fail depending on whether ``owner`` owns a database."""
    url = os.environ.get(DATABASE_URL_ENV, "").strip()
    if url:
        return url
    if require_database_enabled():
        pytest.fail(
            f"{DATABASE_URL_ENV} is required ({REQUIRE_DATABASE_ENV}=1): {owner} owns a database, "
            "so a missing URL must fail instead of skipping the SQL path (rule 075)"
        )
    pytest.skip(f"[database-optin] {DATABASE_URL_ENV} not set — {owner} needs a Postgres/pgvector cluster")


# ── "the schema / the cluster is not there" vs "the test is broken" ──────────────────────

#: SQLSTATE classes that mean *the object is absent*, not *the query is wrong*:
#: ``42P01`` undefined_table, ``3F000`` invalid_schema_name, ``42704`` undefined_object.
#: Deliberately short: ``42883`` (undefined_function) is left out because our own code
#: calling a misspelled function must fail, and a schema that is entirely absent trips
#: ``42P01``/``3F000`` first anyway.
_SCHEMA_ABSENT_STATES = frozenset({"42P01", "3F000", "42704"})

#: SQLSTATE class ``08`` (connection exception) plus the two "server is not accepting" ones.
_CLUSTER_UNREACHABLE_STATES = frozenset({"08000", "08001", "08003", "08004", "08006", "08007", "08P01", "57P03", "53300"})

#: Driver exception names, for drivers that do not expose SQLSTATE on the wrapped object.
_SCHEMA_ABSENT_NAMES = frozenset({"UndefinedTableError", "InvalidSchemaNameError", "UndefinedObjectError"})
_CLUSTER_UNREACHABLE_NAMES = frozenset(
    {
        "ConnectionDoesNotExistError",
        "ConnectionFailureError",
        "CannotConnectNowError",
        "InterfaceError",
    }
)

#: SQLSTATE class ``28`` (invalid authorization specification: ``28000``,
#: ``28P01`` bad password) plus ``53300`` (too many connections).
#:
#: These are **not** "there is no cluster here". A wrong password means the env file, the
#: role, or the secret is wrong; an exhausted pool means connections leak. Both are defects
#: in *our* configuration, and a skip would report them as "the developer has no database" —
#: which is why they fail even on a local run. A bare ``OperationalError`` with no SQLSTATE
#: stays a local-only skip: that one really is "the socket is not there".
_MISCONFIGURED_STATES = frozenset({"28000", "28P01", "53300"})
_MISCONFIGURED_NAMES = frozenset({"InvalidPasswordError", "InvalidAuthorizationSpecificationError", "TooManyConnectionsError"})


class Unavailable(Enum):
    """Why a database-backed test cannot run — never "some exception happened"."""

    SCHEMA_ABSENT = "schema_absent"
    CLUSTER_UNREACHABLE = "cluster_unreachable"
    #: Fail closed everywhere: skipping this would hide a broken credential or a leaked pool.
    MISCONFIGURED = "misconfigured"


def _sqlstate(exc: BaseException) -> str | None:
    """First SQLSTATE found on ``exc`` or its wrapped cause, e.g. ``42P01``.

    Drivers disagree about the attribute name (``pgcode`` for psycopg2, ``sqlstate`` for
    asyncpg) and disagree about where the driver exception lives (``orig`` for SQLAlchemy,
    ``__cause__`` after a re-raise). Only a 5-character upper-case code is accepted, so
    SQLAlchemy's own ``DBAPIError.code`` (a mangled class name) cannot be mistaken for one.
    """
    seen: set[int] = set()
    pending: list[BaseException] = [exc]
    while pending:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        for attribute in ("pgcode", "sqlstate", "code"):
            value = getattr(current, attribute, None)
            if isinstance(value, str) and len(value) == 5 and value.isalnum() and value.upper() == value:
                return value
        pending.extend(
            nested
            for nested in (getattr(current, "orig", None), current.__cause__, current.__context__)
            if isinstance(nested, BaseException)
        )
    return None


def classify_unavailable(exc: BaseException) -> Unavailable | None:
    """``None`` means "re-raise" — the caller must not skip on a guess.

    Pure: no I/O, no pytest, so the decision is unit-testable without a cluster.
    """
    names = {type(exc).__name__} | {
        type(cause).__name__ for cause in (exc.__cause__, getattr(exc, "orig", None)) if isinstance(cause, BaseException)
    }
    state = _sqlstate(exc)
    # Checked before the unreachable sets: ``InvalidAuthorizationSpecificationError`` and
    # ``TooManyConnectionsError`` used to be classified as "cluster unreachable", which let
    # a wrong password skip locally as if the machine had no Postgres.
    if state in _MISCONFIGURED_STATES or names & _MISCONFIGURED_NAMES:
        return Unavailable.MISCONFIGURED
    if state in _SCHEMA_ABSENT_STATES or names & _SCHEMA_ABSENT_NAMES:
        return Unavailable.SCHEMA_ABSENT
    if state in _CLUSTER_UNREACHABLE_STATES or names & _CLUSTER_UNREACHABLE_NAMES:
        return Unavailable.CLUSTER_UNREACHABLE
    # A bare ``OperationalError`` with no SQLSTATE is the DBAPI saying it could not talk to
    # the server (socket reset, DNS, auth handshake) — not a statement-level error.
    if isinstance(exc, OperationalError) and state is None:
        return Unavailable.CLUSTER_UNREACHABLE
    return None


@contextlib.contextmanager
def schema_query(*, owner: str) -> Iterator[None]:
    """Skip only when the schema/cluster is absent; re-raise everything else.

    The narrowing is the point. ``except Exception: pytest.skip(...)`` also catches
    ``AssertionError``, ``KeyError`` and ``TypeError`` — so a bug in the test body, or a real
    product regression, is reported as "schema unavailable" and the suite stays green. Here a
    non-database exception is never intercepted, and a database exception is only intercepted
    when the SQLSTATE proves the object is missing.

    Fail-closed in CI: if the job owns a database (``PALATIUM_REQUIRE_DB=1``) this raises
    instead of skipping, because a cluster the job owns *must* have the migrated schema — a
    skip there means the migrations step or the target is wrong.
    """
    try:
        yield
    except (OperationalError, ProgrammingError) as exc:
        kind = classify_unavailable(exc)
        if kind is Unavailable.MISCONFIGURED:
            # No skip path at all: a bad password or an exhausted pool is our configuration,
            # not the absence of a database. Skipping would hide it until a deploy.
            pytest.fail(f"{owner}: the database answered, and the answer was 'your access is wrong': {exc}")
        if kind is Unavailable.SCHEMA_ABSENT:
            if require_database_enabled():
                pytest.fail(f"{owner} owns a database, so a missing schema is a broken job, not a skip: {exc}")
            pytest.skip(f"[schema-unavailable] {owner}: {exc}")
        if kind is Unavailable.CLUSTER_UNREACHABLE:
            if require_database_enabled():
                pytest.fail(f"{owner} owns a database but could not reach it: {exc}")
            pytest.skip(f"[database-optin] {owner}: cluster unreachable: {exc}")
        raise
