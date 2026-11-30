# tests/unit/test_schema_unavailable_classification.py

"""``try/except Exception: pytest.skip(...)`` is how a real bug becomes a green run (075).

``tests/integration/test_knowledge_postgres_search.py`` used to wrap its whole body in
``except Exception`` and skip. That also catches ``AssertionError``, ``KeyError`` and
``TypeError``: a product regression, or a bug in the test itself, was reported as
"knowledge schema unavailable" — with a reason string that looks intentional. The suite
stayed green and nobody read the skip.

The replacement has two halves, both tested here:

1. :func:`classify_unavailable` — a pure decision on the exception, by SQLSTATE or driver
   class name. ``None`` means "re-raise". No I/O, so no cluster is needed to test it.
2. :func:`schema_query` — the context manager the test body runs inside. Its whole value is
   what it does *not* catch, so every "must propagate" case below is the real repro of the
   original defect.
"""

from __future__ import annotations

import pytest

from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, ProgrammingError

from tests.support.database import (
    REQUIRE_DATABASE_ENV,
    Unavailable,
    classify_unavailable,
    schema_query,
)

_OWNER = "tests/unit/test_schema_unavailable_classification.py"


class _DriverError(Exception):
    """Stand-in for a driver exception that only carries a SQLSTATE attribute.

    Class-level annotations instead of dynamic ``setattr``: ``None`` means "the driver did
    not expose this attribute", which is exactly what the classifier must tolerate.
    """

    sqlstate: str | None = None
    pgcode: str | None = None

    def __init__(self, message: str, *, sqlstate: str | None = None, pgcode: str | None = None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate
        self.pgcode = pgcode


def _programming_error(*, sqlstate: str | None = None, pgcode: str | None = None) -> ProgrammingError:
    return ProgrammingError("SELECT 1", {}, orig=_DriverError("boom", sqlstate=sqlstate, pgcode=pgcode))


def _operational_error(*, sqlstate: str | None = None, orig: BaseException | None = None) -> OperationalError:
    return OperationalError("SELECT 1", {}, orig=orig if orig is not None else _DriverError("boom", sqlstate=sqlstate))


# ── the decision ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("sqlstate", ("42P01", "3F000", "42704"))
def test_an_absent_object_is_schema_absent(sqlstate: str) -> None:
    """The three SQLSTATEs that mean "this relation/schema/object does not exist here"."""
    assert classify_unavailable(_programming_error(sqlstate=sqlstate)) is Unavailable.SCHEMA_ABSENT


def test_psycopg_style_pgcode_is_read_too() -> None:
    """psycopg2 names the attribute ``pgcode``; asyncpg names it ``sqlstate`` — both are read."""
    assert classify_unavailable(_programming_error(pgcode="42P01")) is Unavailable.SCHEMA_ABSENT


@pytest.mark.parametrize("sqlstate", ("08000", "08006", "57P03"))
def test_a_connection_class_failure_is_cluster_unreachable(sqlstate: str) -> None:
    assert classify_unavailable(_operational_error(sqlstate=sqlstate)) is Unavailable.CLUSTER_UNREACHABLE


@pytest.mark.parametrize("sqlstate", ("28000", "28P01", "53300"))
def test_bad_credentials_and_an_exhausted_pool_are_misconfiguration(sqlstate: str) -> None:
    """Class 28 and ``53300`` are *our* configuration, not "there is no cluster here".

    They used to be classified as ``CLUSTER_UNREACHABLE``, which made a wrong password skip
    on a developer machine — the exact shape of a skip that hides a broken env file. They are
    now their own class, and :func:`schema_query` gives that class no skip path at all.
    """
    assert classify_unavailable(_operational_error(sqlstate=sqlstate)) is Unavailable.MISCONFIGURED


@pytest.mark.parametrize("name", ("InvalidPasswordError", "InvalidAuthorizationSpecificationError", "TooManyConnectionsError"))
def test_misconfiguration_is_recognized_by_driver_class_name_too(name: str) -> None:
    """Not every driver exposes SQLSTATE; the class name is the fallback."""
    driver_error = type(name, (_DriverError,), {})("boom")
    assert classify_unavailable(OperationalError("SELECT 1", {}, orig=driver_error)) is Unavailable.MISCONFIGURED


def test_a_bare_operational_error_is_cluster_unreachable() -> None:
    """The DBAPI's own "I could not talk to the server" has no SQLSTATE at all."""
    assert classify_unavailable(_operational_error()) is Unavailable.CLUSTER_UNREACHABLE


@pytest.mark.parametrize(
    "exc",
    (
        ValueError("not a database problem"),
        KeyError("hits"),
        TypeError("NoneType is not subscriptable"),
        AssertionError("len(result.hits) >= 1"),
        IntegrityError("INSERT", {}, orig=_DriverError("duplicate key", sqlstate="23505")),
        ProgrammingError("SELECT 1", {}, orig=_DriverError("syntax error", sqlstate="42601")),
        ProgrammingError("SELECT 1", {}, orig=_DriverError("undefined function", sqlstate="42883")),
        OperationalError("SELECT 1", {}, orig=_DriverError("cancelled", sqlstate="57014")),
    ),
)
def test_anything_else_is_not_classified_and_must_be_re_raised(exc: BaseException) -> None:
    """``None`` is the whole contract: no SQLSTATE match, no skip.

    ``42601`` (syntax error) and ``42883`` (undefined function) are the interesting pair: a
    schema that is entirely absent trips ``42P01``/``3F000`` first, so these two mean *our*
    SQL is wrong and must fail, never be reported as an environment problem.
    """
    assert classify_unavailable(exc) is None


def test_the_sqlstate_is_found_through_the_cause_chain() -> None:
    """A wrapped driver error is still a driver error; ``raise ... from`` must not hide it."""
    driver_exc = _DriverError("relation does not exist", sqlstate="42P01")
    wrapped = ProgrammingError("SELECT 1", {}, orig=driver_exc)
    wrapped.__cause__ = driver_exc

    assert classify_unavailable(wrapped) is Unavailable.SCHEMA_ABSENT


def test_a_sqlalchemy_code_attribute_is_not_mistaken_for_a_sqlstate() -> None:
    """``DBAPIError.code`` is a mangled driver class name (``f405``), not a SQLSTATE."""
    error = DBAPIError("SELECT 1", {}, orig=_DriverError("weird failure"))

    assert isinstance(error.code, str)
    assert classify_unavailable(error) is None


# ── the behaviour: what must NOT be swallowed ────────────────────────────────────────────


@pytest.mark.parametrize(
    "exc",
    (
        AssertionError("the product returned zero hits"),
        ValueError("the port parsed the query wrong"),
        RuntimeError("anything at all"),
    ),
)
def test_a_non_database_exception_propagates_out_of_the_guard(exc: BaseException) -> None:
    """**The repro of the original defect.** Under ``except Exception`` these became skips."""
    with pytest.raises(type(exc)), schema_query(owner=_OWNER):
        raise exc


def test_an_unclassified_database_exception_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SQL syntax error is ours to fix: it must fail even on a developer machine."""
    monkeypatch.delenv(REQUIRE_DATABASE_ENV, raising=False)
    error = ProgrammingError("SELECT 1", {}, orig=_DriverError("syntax error", sqlstate="42601"))

    with pytest.raises(ProgrammingError), schema_query(owner=_OWNER):
        raise error


def test_an_absent_schema_skips_on_a_developer_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REQUIRE_DATABASE_ENV, raising=False)

    with (
        pytest.raises(pytest.skip.Exception, match=r"\[schema-unavailable\]"),
        schema_query(owner=_OWNER),
    ):
        raise _programming_error(sqlstate="42P01")


def test_an_unreachable_cluster_skips_on_a_developer_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REQUIRE_DATABASE_ENV, raising=False)

    with (
        pytest.raises(pytest.skip.Exception, match=r"\[database-optin\]"),
        schema_query(owner=_OWNER),
    ):
        raise _operational_error(sqlstate="08006")


@pytest.mark.parametrize(
    "error, failed_reason",
    (
        (_programming_error(sqlstate="42P01"), "missing schema"),
        (_operational_error(sqlstate="08006"), "could not reach"),
    ),
)
def test_a_job_that_owns_the_database_fails_instead_of_skipping(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, failed_reason: str
) -> None:
    """Fail-closed: the disposable job runs migrations, so an absent schema there is a bug.

    Without this branch the new ``integration-db-disposable`` job could skip on a broken
    migration and still look like it "verified 0 skips" — the exact hole 075 closes.
    """
    monkeypatch.setenv(REQUIRE_DATABASE_ENV, "1")

    with pytest.raises(pytest.fail.Exception, match=failed_reason), schema_query(owner=_OWNER):
        raise error


@pytest.mark.parametrize("sqlstate", ("28P01", "28000", "53300"))
def test_misconfiguration_fails_even_on_a_developer_machine(monkeypatch: pytest.MonkeyPatch, sqlstate: str) -> None:
    """**No skip path exists for this class.** The env is unset here — the strictest case.

    A wrong password or an exhausted pool must never read as "the developer has no database":
    the first hides a broken ``env/.env``, the second hides a connection leak. Both then get
    discovered in production, because a local run reported them as ordinary skips.
    """
    monkeypatch.delenv(REQUIRE_DATABASE_ENV, raising=False)

    with (
        pytest.raises(pytest.fail.Exception, match="your access is wrong"),
        schema_query(owner=_OWNER),
    ):
        raise _operational_error(sqlstate=sqlstate)


def test_an_operational_error_without_sqlstate_is_still_a_local_only_skip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The contrast that makes the previous test meaningful.

    A bare ``OperationalError`` is the DBAPI saying "I could not reach a server": genuinely
    an environment absence, so it skips locally — and fails in a job that owns the database.
    """
    monkeypatch.delenv(REQUIRE_DATABASE_ENV, raising=False)
    with (
        pytest.raises(pytest.skip.Exception, match=r"\[database-optin\]"),
        schema_query(owner=_OWNER),
    ):
        raise _operational_error()

    monkeypatch.setenv(REQUIRE_DATABASE_ENV, "1")
    with pytest.raises(pytest.fail.Exception, match="could not reach"), schema_query(owner=_OWNER):
        raise _operational_error()


def test_the_guard_is_a_no_op_when_the_body_succeeds() -> None:
    """It must not touch the happy path — no flag, no env, no cluster."""
    with schema_query(owner=_OWNER):
        marker = "ran"
    assert marker == "ran"
