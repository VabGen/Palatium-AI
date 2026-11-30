# tests/unit/test_retention_job_graph_wiring.py

"""The retention CLI owns the graph driver it builds — and must survive a bad shutdown.

``jobs.retention._async_main`` creates a ``GraphFactRetentionPort`` per run and closes it in
``finally``. Two failure modes are pinned here, because both are silent in a log-only world:

* a run that never closes the driver leaks a connection pool on every CronJob tick;
* a run whose *close* raises must not report exit code 3: the pass may already have
  redacted and deleted facts, and "the driver refused to shut down" is a warning, not a
  reason to tell the operator the destructive pass failed.
"""

from __future__ import annotations

import pytest

from palatium_ai.jobs import retention as retention_job

# Async tests carry the mark individually; the ``_DB_CLASSES`` check below is sync.


class _GraphPort:
    """Records the calls the handler and the CLI make on the run's graph port."""

    def __init__(self, *, close_error: BaseException | None = None) -> None:
        self.due = 0
        self.calls: list[str] = []
        self.closed = False
        self._close_error = close_error

    async def count_pii_due(self, *, cutoff: object) -> int:
        self.calls.append("count")
        return self.due

    async def redact_pii_due(self, *, cutoff: object, limit: int) -> int:
        self.calls.append("redact")
        return 0

    async def delete_redacted(self, *, cutoff: object, limit: int) -> int:
        self.calls.append("delete")
        return 0

    async def aclose(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


class _FakeEngine:
    async def dispose(self) -> None:
        return None


def _install(monkeypatch: pytest.MonkeyPatch, port: _GraphPort | None) -> None:
    monkeypatch.setattr(
        retention_job,
        "create_session_factory",
        lambda _settings: (_FakeEngine(), object()),
    )
    monkeypatch.setattr(retention_job, "build_blob_store", lambda _settings: object())
    monkeypatch.setattr(
        retention_job,
        "build_graph_fact_retention_port",
        lambda _settings: port,
    )


@pytest.mark.asyncio()
async def test_cli_closes_the_graph_port_it_built(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = _GraphPort()
    _install(monkeypatch, port)

    code = await retention_job._async_main(["--class", "neo4j_memory_fact"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS
    # The class ran against the graph port (dry-run by default: plan only).
    assert port.calls == ["count"]
    assert port.closed is True, "a one-shot CronJob must not leak the driver"
    assert "- neo4j_memory_fact: action=anonymize" in out.out


@pytest.mark.asyncio()
async def test_a_failing_close_does_not_turn_a_finished_pass_into_exit_3(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The pass completed; shutdown is a resource warning, not a failed erase."""
    port = _GraphPort(close_error=OSError("connection reset while closing"))
    _install(monkeypatch, port)

    code = await retention_job._async_main(["--class", "neo4j_memory_fact"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS
    assert port.closed is True
    assert "retention job failed" not in out.err
    assert "connection reset while closing" not in out.err, "the message may quote the endpoint"


@pytest.mark.asyncio()
async def test_execute_redacts_through_the_wired_handler(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = _GraphPort()
    port.due = 2
    _install(monkeypatch, port)

    code = await retention_job._async_main(["--class", "neo4j_memory_fact", "--execute"])

    out = capsys.readouterr()
    assert code == retention_job.EXIT_SUCCESS
    assert port.calls == ["count", "redact", "delete"]
    assert port.closed is True
    assert "redacted=0" in out.out
    assert "deleted=0" in out.out


@pytest.mark.asyncio()
async def test_close_helper_is_a_no_op_without_a_graph() -> None:
    await retention_job._close_graph_retention(None)


@pytest.mark.asyncio()
async def test_a_file_only_class_never_builds_a_graph_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``sanitation_backup`` needs no session factory, so no graph driver is opened for it."""

    def _must_not_build(_settings: object) -> object:
        msg = "a file-only class must not open a graph driver"
        raise AssertionError(msg)

    monkeypatch.setattr(retention_job, "build_graph_fact_retention_port", _must_not_build)

    code = await retention_job._async_main(["--class", "sanitation_backup"])

    assert code == retention_job.EXIT_SUCCESS


def test_selecting_the_graph_class_alone_takes_the_wired_path() -> None:
    """Without this, ``--class neo4j_memory_fact`` skips the DB branch and prints a policy.

    ``needs_db`` decides between "build handlers" and "policy snapshot"; a graph class left
    out of it would look like it ran while nothing ever touched the graph.
    """
    assert "neo4j_memory_fact" in retention_job._DB_CLASSES
