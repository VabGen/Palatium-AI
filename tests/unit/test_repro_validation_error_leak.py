# tests/unit/test_repro_validation_error_leak.py

"""Regression gate (2026-11-27 audit): the extract worker must not log ``input_value``.

Pydantic v2 renders the offending value in the exception text
(``[type=string_type, input_value={'credential': 'AKIA...'}, ...]``). The extract worker
used to do exactly what ``020`` forbids — ``logger.error(..., error=str(exc))`` and
``job_queue.fail(..., error=str(exc))`` — so a schema mistake with an LLM payload copied
a credential into the log stream and into ``memory.extract_jobs.last_error``, where it
outlives the process and is read by operators. Both sinks now go through
``sanitize_error``; this file is the gate that keeps them there.

The fix is not "do not log the error": it is to log ``type(exc).__name__`` and a rule id
(or ``redact_text``) on both paths. The test asserts the **value** never appears; the
precondition proves the exception really does carry it, so a green test cannot be an
artifact of pydantic changing its message format silently (that would need a new repro).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

import pytest

from pydantic import BaseModel, ValidationError

from palatium_ai.application.services import memory_extract
from palatium_ai.application.services.memory_extract import MemoryExtractService
from palatium_ai.domain.memory.extract_queue import ExtractJobRecord

if TYPE_CHECKING:
    from collections.abc import Sequence

pytestmark = pytest.mark.asyncio()

_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"


class _ExtractPayload(BaseModel):
    text: str


class _CapturingQueue:
    """Only the two calls ``_run_claimed`` makes on a failure path."""

    def __init__(self) -> None:
        self.failed: list[tuple[UUID, str]] = []

    async def complete(self, job_id: UUID) -> None:
        _ = job_id

    async def fail(self, job_id: UUID, *, error: str) -> None:
        self.failed.append((job_id, error))


class _CapturingLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def error(self, event: str, **fields: object) -> None:
        self.events.append((event, dict(fields)))

    def warning(self, event: str, **fields: object) -> None:
        self.events.append((event, dict(fields)))

    def info(self, event: str, **fields: object) -> None:
        self.events.append((event, dict(fields)))


def _validation_error_with_secret() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _ExtractPayload.model_validate({"text": {"credential": _AWS_KEY}})
    return caught.value


def _service(queue: _CapturingQueue) -> MemoryExtractService:
    # ``_run_claimed`` touches only ``_job_queue`` and ``_process_with_lease`` (replaced
    # below); the collaborators exist to satisfy the constructor, not to run a turn.
    return MemoryExtractService(
        harness=cast("Any", object()),
        memory_keeper=cast("Any", object()),
        memory_port=cast("Any", object()),
        memory_persistence=cast("Any", object()),
        job_queue=cast("Any", queue),
    )


async def test_validation_error_input_value_never_reaches_logs_or_last_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The 2026-11-27 repro is green now: both sinks go through ``sanitize_error``
    # (``type`` for the log, code-only for ``last_error``), so the marker was removed
    # instead of the test being deleted. Precondition stays: the exception really does
    # carry the value, otherwise this gate would pass for the wrong reason.
    exc = _validation_error_with_secret()
    # Precondition: the exception text really contains the value (not a format assumption).
    assert _AWS_KEY in str(exc)

    queue = _CapturingQueue()
    logger = _CapturingLogger()
    monkeypatch.setattr(memory_extract, "logger", logger)

    service = _service(queue)

    async def _boom(_job: object, _job_id: UUID) -> None:
        raise exc

    monkeypatch.setattr(service, "_process_with_lease", _boom)

    record = ExtractJobRecord(id=uuid4(), thread_id="repro-thread", task_id="repro-task")
    await service._run_claimed(record)

    captured: Sequence[tuple[UUID, str]] = queue.failed
    assert len(captured) == 1
    assert _AWS_KEY not in captured[0][1]

    failures = [fields for event, fields in logger.events if event == "memory_extract.failed"]
    assert failures
    assert _AWS_KEY not in str(failures[0].get("error", ""))
