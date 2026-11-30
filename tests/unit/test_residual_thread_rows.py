"""P1-1 follow-up: residual ``thread:`` rows are measured, never guessed or deleted.

The decision (owner, 2026-11-27) was explicit: add a metric for ``memory.entries`` rows
owned by a thread that has no ``sessions`` row — measurement only. The number decides
whether option (b) (a dedicated owner column on ``memory.entries``) is worth a migration,
so it must be honest in both directions:

* ``rows=N`` is a measurement (``N`` may be ``0``);
* ``not measured (reason)`` is printed when no count exists — a zero for "the query never
  ran" would read as "no residue" and hide exactly the case the metric exists to find.

Nothing here deletes: the port issues one ``SELECT`` against the SECURITY DEFINER function.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.infrastructure.memory.residual_thread_report import PostgresResidualThreadPort
from palatium_ai.jobs.retention import _emit_residual, _measure_residual


class _CountingResult:
    def __init__(self, value: int) -> None:
        self._value = value

    def scalar_one(self) -> int:
        return self._value


class _CountingSession:
    def __init__(self, value: int | None = None, *, error: BaseException | None = None) -> None:
        self._value = value
        self._error = error
        self.statements: list[str] = []

    async def execute(self, statement: object) -> _CountingResult:
        self.statements.append(str(statement))
        if self._error is not None:
            raise self._error
        assert self._value is not None
        return _CountingResult(self._value)

    async def __aenter__(self) -> _CountingSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _factory(session: _CountingSession) -> Callable[[], _CountingSession]:
    """Shape the fake like ``async_sessionmaker``: callable → async context manager."""
    return lambda: session


@pytest.mark.asyncio()
async def test_port_issues_one_read_only_select_of_the_aggregate_rpc() -> None:
    session = _CountingSession(0)
    port = PostgresResidualThreadPort(_factory(session))  # type: ignore[arg-type]

    assert await port.count_rows() == 0
    assert len(session.statements) == 1
    sql = session.statements[0].lower()
    assert sql.startswith("select memory.residual_thread_row_count()")
    # A measurement must never be able to delete: the statement is a single SELECT.
    assert "delete" not in sql
    assert "update" not in sql
    assert "insert" not in sql


@pytest.mark.asyncio()
async def test_a_measured_zero_is_published_as_zero_not_as_unknown() -> None:
    rows, gap = await _measure_residual(_factory(_CountingSession(0)))  # type: ignore[arg-type]

    assert (rows, gap) == (0, None)
    assert agent_metrics.memory_residual_thread_rows() == 0


@pytest.mark.asyncio()
async def test_a_failed_measurement_reports_the_type_and_keeps_the_gauge_unknown() -> None:
    session = _CountingSession(error=RuntimeError("function memory.residual_thread_row_count() does not exist"))
    before = agent_metrics.memory_residual_thread_rows()

    rows, gap = await _measure_residual(_factory(session))  # type: ignore[arg-type]

    # The *type*, not the message: a DB error quotes the statement and its parameters.
    assert (rows, gap) == (None, "RuntimeError")
    assert agent_metrics.memory_residual_thread_rows() == before, "a failed read must not publish a number"


def test_emit_distinguishes_measured_zero_from_not_measured(capsys: pytest.CaptureFixture[str]) -> None:
    _emit_residual(0, None)
    _emit_residual(None, "no database access")
    captured = capsys.readouterr()

    # A measured zero is operator output; a missing measurement is an error line, so a
    # dashboard scraping stdout can never read "no residue" out of "the query never ran".
    assert "residual-thread-rows: rows=0" in captured.out
    assert "not measured (no database access)" in captured.err
    assert "not measured" not in captured.out
