# tests/unit/test_retention_job_reconfirm_is_not_a_gate.py

"""The re-confirmation count is a measurement; it must not decide the retention job's outcome.

``VerifiedReconfirmReporter`` is observability (ADR 0008, memory-max-pro §18). The job's own
contract is retention, and its most expensive mode is ``--execute``: destructive work that
has already happened by the time the count is taken. Two failure modes are pinned here:

* **a failed count does not fail the run** — the retention report is still printed and the
  exit code still says "retention succeeded". A missing aggregate function (migration
  ``q7r8s9t0u1v2`` not applied) is a realistic trigger, and it is not a ``RuntimeError``, so
  the job's own ``except (OSError, RuntimeError, ValueError)`` would not even catch it;
* **a failed count is not silence** — the operator reads ``not measured (<reason>)``, which is
  a different state from ``due=0`` ("measured, nothing due") and from ``suppressed`` ("cohort too
  small to publish"). Printing a zero for an unmeasured count would be a lie the dashboard
  cannot detect.
"""

from __future__ import annotations

import pytest

from sqlalchemy.exc import ProgrammingError

from palatium_ai.jobs import retention as retention_job

_DUE = 7


class _FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


class _FixedPort:
    """Counts ``_DUE``; the point is the printed line, not the query."""

    def __init__(self, _session_factory: object) -> None:
        pass

    async def count_due(self, **_kwargs: object) -> int:
        return _DUE


class _FixedResidualPort:
    """The other report-only measurement: a measured zero, so its line stays on stdout."""

    def __init__(self, _session_factory: object) -> None:
        pass

    async def count_rows(self) -> int:
        return 0


class _RuntimeErrorPort:
    def __init__(self, _session_factory: object) -> None:
        pass

    async def count_due(self, **_kwargs: object) -> int:
        msg = "connection reset by peer"
        raise RuntimeError(msg)


class _MissingFunctionPort:
    """What a database without migration ``q7r8s9t0u1v2`` actually raises."""

    def __init__(self, _session_factory: object) -> None:
        pass

    async def count_due(self, **_kwargs: object) -> int:
        raise ProgrammingError(
            "SELECT memory.verified_reconfirm_due_count(:a, :b, :c)",
            {},
            Exception("function does not exist"),
        )


class _BrokenResidualPort:
    """What a database without migration ``r9t0u1v2w3x4`` actually raises."""

    def __init__(self, _session_factory: object) -> None:
        pass

    async def count_rows(self) -> int:
        raise ProgrammingError(
            "SELECT memory.residual_thread_row_count()",
            {},
            Exception("function does not exist"),
        )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    port_cls: type,
    residual_cls: type = _FixedResidualPort,
) -> _FakeEngine:
    """Replace the DB edges only: handlers fall back to the policy snapshot (no I/O)."""
    engine = _FakeEngine()
    monkeypatch.setattr(retention_job, "create_session_factory", lambda _settings: (engine, object()))
    monkeypatch.setattr(retention_job, "build_blob_store", lambda _settings: object())
    monkeypatch.setattr(retention_job, "_handlers_for", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(retention_job, "PostgresVerifiedReconfirmPort", port_cls)
    monkeypatch.setattr(retention_job, "PostgresResidualThreadPort", residual_cls)
    return engine


@pytest.mark.asyncio()
async def test_a_measured_count_is_printed_as_a_number(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine = _install(monkeypatch, _FixedPort)

    code = await retention_job._async_main(["--class", "memory_medium"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS
    assert f"verified-reconfirm: due={_DUE}" in out.out
    # Both report-only measurements are printed from the same run, each in its own state.
    assert "residual-thread-rows: rows=0" in out.out
    assert "not measured" not in out.err
    assert engine.disposed is True, "the engine must be released even on the measurement path"


@pytest.mark.asyncio()
@pytest.mark.parametrize("port_cls", (_RuntimeErrorPort, _MissingFunctionPort))
async def test_a_failed_count_does_not_fail_the_retention_report(
    port_cls: type,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine = _install(monkeypatch, port_cls)

    code = await retention_job._async_main(["--class", "memory_medium"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS, "retention succeeded; the count is not its gate"
    # The report of the pass survives — on ``--execute`` this is the only record of it.
    assert "retention job (dry-run)" in out.out
    assert "classes: 1" in out.out
    assert "- memory_medium: action=" in out.out
    # And the failure is visible, by type rather than by a possibly-tenant-bearing message.
    assert "verified-reconfirm: not measured" in out.err
    assert "verified-reconfirm: due=" not in out.out, "an unmeasured count must never print as a number"
    assert engine.disposed is True


@pytest.mark.asyncio()
async def test_a_run_without_a_database_says_so_instead_of_staying_silent(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``report_only`` touches no store: "0 printed for not measured" would still be a lie."""
    engine = _install(monkeypatch, _FixedPort)

    code = await retention_job._async_main(["--class", "report_only"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS
    assert "verified-reconfirm: not measured (no database access)" in out.err
    assert "verified-reconfirm: due=" not in out.out
    assert "residual-thread-rows: not measured (no database access)" in out.err
    assert "residual-thread-rows: rows=" not in out.out
    assert engine.disposed is False, "no engine is created for a run that touches no database"


@pytest.mark.asyncio()
async def test_a_missing_residual_rpc_does_not_fail_the_retention_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Migration ``r9t0u1v2w3x4`` absent is "not measured", never a failed retention pass."""
    engine = _install(monkeypatch, _FixedPort, _BrokenResidualPort)

    code = await retention_job._async_main(["--class", "memory_medium"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS, "the residual count is a measurement, not a gate"
    assert "- memory_medium: action=" in out.out
    assert "residual-thread-rows: not measured (ProgrammingError)" in out.err
    assert "residual-thread-rows: rows=" not in out.out, "an unmeasured residue must never print as 0"
    # The other report is unaffected: one broken RPC cannot hide the other number.
    assert f"verified-reconfirm: due={_DUE}" in out.out
    assert engine.disposed is True
