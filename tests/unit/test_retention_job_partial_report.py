# tests/unit/test_retention_job_partial_report.py

"""A failing retention class must not erase the report of the classes that already finished.

On ``--execute`` the printed report is the audit trail of destructive work. Historically a
handler failure left ``RetentionOrchestrator.run`` with the completed reports in a local list:
they died with the exception, the CLI printed nothing, and (because SQLAlchemy errors are not
``OSError``/``RuntimeError``/``ValueError``) the process died with a traceback instead of the
documented exit code 3.

Pinned here:

* the orchestrator stops at the first broken class (fail-closed, later classes do not run on a
  database that just refused a statement) but carries the finished reports out
  (``RetentionClassError.completed``);
* the CLI prints them with the same shape as a full pass, marks the header ``partial``, returns
  ``EXIT_RUNTIME_ERROR``, and still prints exactly one re-confirmation line — "not measured
  (retention pass failed)", never a number it did not measure;
* the failure text carries the class and the exception *type* only: SQLAlchemy's message quotes
  the statement and its bound parameters, and retention parameters include tenant ids.
"""

from __future__ import annotations

import pytest

from sqlalchemy.exc import OperationalError

from palatium_ai.application.services.retention.orchestrator import (
    RetentionClassError,
    RetentionOrchestrator,
)
from palatium_ai.domain.policies.retention import DEFAULT_RETENTION_WINDOWS, RetentionClass
from palatium_ai.domain.ports.retention import RetentionClassReport
from palatium_ai.jobs import retention as retention_job

_TENANT_PARAM = "tenant-id-that-must-not-be-logged"


def _report(retention_class: RetentionClass) -> RetentionClassReport:
    return RetentionClassReport(retention_class=retention_class, action="delete", candidates=1)


class _ReportingHandler:
    def __init__(self, retention_class: RetentionClass) -> None:
        self.retention_class = retention_class
        self.calls = 0

    async def plan(self, *, limit: int) -> RetentionClassReport:
        self.calls += 1
        return _report(self.retention_class)

    async def execute(self, *, limit: int) -> RetentionClassReport:
        self.calls += 1
        return _report(self.retention_class)


class _BrokenHandler:
    def __init__(self, retention_class: RetentionClass) -> None:
        self.retention_class = retention_class

    async def plan(self, *, limit: int) -> RetentionClassReport:
        raise OperationalError(
            "DELETE FROM memory.entries WHERE user_id = :user_id",
            {"user_id": _TENANT_PARAM},
            Exception("deadlock detected"),
        )

    async def execute(self, *, limit: int) -> RetentionClassReport:
        return await self.plan(limit=limit)


class _FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


def _install_handlers(monkeypatch: pytest.MonkeyPatch, handlers: dict[RetentionClass, object]) -> _FakeEngine:
    engine = _FakeEngine()
    monkeypatch.setattr(retention_job, "create_session_factory", lambda _settings: (engine, object()))
    monkeypatch.setattr(retention_job, "build_blob_store", lambda _settings: object())
    monkeypatch.setattr(retention_job, "_handlers_for", lambda *_args, **_kwargs: handlers)
    return engine


@pytest.mark.asyncio()
async def test_the_pass_stops_at_the_first_broken_class_and_carries_the_finished_reports() -> None:
    first = _ReportingHandler("memory_medium")
    broken = _BrokenHandler("memory_pii")
    never = _ReportingHandler("memory_episode")
    orchestrator = RetentionOrchestrator(
        windows=DEFAULT_RETENTION_WINDOWS,
        handlers={first.retention_class: first, broken.retention_class: broken, never.retention_class: never},
    )

    with pytest.raises(RetentionClassError) as caught:
        await orchestrator.run(classes=("memory_medium", "memory_pii", "memory_episode"), dry_run=True)

    failure = caught.value
    assert failure.retention_class == "memory_pii"
    assert tuple(report.retention_class for report in failure.completed) == ("memory_medium",)
    assert isinstance(failure.__cause__, OperationalError), "a debugger must still see the original"
    assert never.calls == 0, "later classes do not run on a database that just refused a statement"
    # The message is loggable: class + type, never the statement or its bound parameters.
    assert "memory_pii" in str(failure)
    assert "OperationalError" in str(failure)
    assert _TENANT_PARAM not in str(failure)
    assert "DELETE FROM" not in str(failure)


@pytest.mark.asyncio()
async def test_the_cli_prints_the_partial_report_and_exits_3(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine = _install_handlers(
        monkeypatch,
        {"memory_medium": _ReportingHandler("memory_medium"), "memory_pii": _BrokenHandler("memory_pii")},
    )

    code = await retention_job._async_main(["--class", "memory_medium", "--class", "memory_pii"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_RUNTIME_ERROR
    # Same shape as a full report, but the header says the pass did not complete.
    assert "retention job (dry-run, partial)" in out.out
    assert "classes: 1" in out.out
    assert "- memory_medium: action=delete" in out.out
    assert "memory_pii:" not in out.out, "a class that failed has no report to print"
    # Failure line: class + type, no statement, no parameters.
    assert "retention class 'memory_pii' failed: OperationalError" in out.err
    assert _TENANT_PARAM not in out.err
    assert "DELETE FROM" not in out.err
    # The measurement did not happen, and that is stated — never an unmeasured zero.
    assert "verified-reconfirm: not measured (retention pass failed)" in out.err
    assert "verified-reconfirm: due=" not in out.out
    assert engine.disposed is True


@pytest.mark.asyncio()
async def test_a_database_failure_before_the_first_class_also_reports_no_measurement(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _refuse(_settings: object) -> object:
        raise OperationalError(
            "SELECT 1 FROM memory.entries WHERE user_id = :user_id",
            {"user_id": _TENANT_PARAM},
            Exception("connection refused"),
        )

    monkeypatch.setattr(retention_job, "create_session_factory", _refuse)

    code = await retention_job._async_main(["--class", "memory_medium"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_RUNTIME_ERROR
    assert "retention job failed: OperationalError" in out.err
    assert _TENANT_PARAM not in out.err, "SQLAlchemy quotes bound parameters; the type is enough"
    assert "verified-reconfirm: not measured (retention pass failed)" in out.err
    assert "retention job (dry-run" not in out.out, "nothing ran, so there is no pass to report"
