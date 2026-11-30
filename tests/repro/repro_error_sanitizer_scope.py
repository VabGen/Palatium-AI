"""REPRO (narrative) — error text must not carry a secret or a user quote.

Status: **fixed**. This file was written red (the import of
``palatium_ai.core.observability.error_report`` failed) and is kept as the narrative of the
defect: it is excluded from collection by ``tests/repro/conftest.py``, and the same
contracts now run in CI as ``tests/unit/test_error_report_sanitizer.py``. If that file is
ever deleted, this one still shows what ``str(ValidationError)`` leaked and why.

Why it matters
--------------
Pydantic v2 renders the offending value in ``ValidationError.__str__``:

    [type=string_type, input_value={'credential': 'AKIA...', 'quote': '...'}, ...]

``MemoryExtractService._run_claimed`` writes ``str(exc)`` into
``memory.extract_jobs.last_error`` (a durable column read by operators), and the
``memory_consolidate`` CLI prints ``f"error: {exc}"`` to stderr (CronJob logs). Both
survive the request that produced them, which is exactly what ``020`` forbids.

Proposed contract (see the diff in the audit message)
-----------------------------------------------------
* ``ErrorCode`` is a closed ``Literal`` — a typo cannot smuggle free text into the field.
* ``sanitize_error(exc)`` returns only ``"<code>"`` by default: no message, so no secret
  and no user quote can ride along. ``detail="type"`` adds ``":<ExceptionClassName>"``.
* ``detail="text"`` is the explicit, opt-in debug mode: ``redact_text`` + one ``max_len``
  for every mode. The two sinks below must never use it — the test pins the default.

Run: ``uv run pytest tests/repro/repro_error_sanitizer_scope.py -q``
"""

from __future__ import annotations

import pytest

from pydantic import BaseModel, ValidationError

_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
_USER_QUOTE = "цитата пользователя: зарплата 250000, никому не показывать"
#: Pydantic abbreviates the middle of ``input_value`` (``'AKIAIOSFO...арплата 250000'``), so
#: the leak is a *fragment* of the credential and the tail of the quote — still a leak.
_AWS_FRAGMENT = _AWS_KEY[:9]
_QUOTE_FRAGMENT = "показывать"


class _Payload(BaseModel):
    text: str


def _leaky_validation_error() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _Payload.model_validate({"text": {"credential": _AWS_KEY, "quote": _USER_QUOTE}})
    return caught.value


def test_precondition_the_exception_really_carries_both() -> None:
    """If pydantic ever stops rendering ``input_value``, this repro must be rewritten."""
    text = str(_leaky_validation_error())
    assert _AWS_FRAGMENT in text
    assert _QUOTE_FRAGMENT in text


def test_default_sanitizer_drops_secret_and_user_quote() -> None:
    from palatium_ai.core.observability.error_report import sanitize_error

    safe = sanitize_error(_leaky_validation_error())

    assert "validation" in safe
    assert _AWS_FRAGMENT not in safe
    assert _QUOTE_FRAGMENT not in safe
    assert "зарплата" not in safe


def test_every_mode_respects_one_max_len() -> None:
    from palatium_ai.core.observability.error_report import sanitize_error

    for detail in ("none", "type", "text"):
        safe = sanitize_error(_leaky_validation_error(), detail=detail, max_len=40)
        assert len(safe) <= 40
        assert _AWS_FRAGMENT not in safe


def test_error_code_is_a_closed_list() -> None:
    from palatium_ai.core.observability.error_report import ErrorCode, error_code_for

    # A closed Literal, not ``str``: the field cannot be used as a text channel.
    assert "validation" in str(ErrorCode)
    assert error_code_for(_leaky_validation_error()) == "validation"


@pytest.mark.asyncio()
async def test_memory_extract_last_error_never_carries_the_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The durable sink: ``memory.extract_jobs.last_error`` + the failure log event."""
    from uuid import uuid4

    from palatium_ai.application.services import memory_extract
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.domain.memory.extract_queue import ExtractJobRecord

    captured: list[str] = []

    class _Queue:
        async def complete(self, _job_id: object) -> None:
            return None

        async def fail(self, _job_id: object, *, error: str) -> None:
            captured.append(error)

    class _Logger:
        def error(self, _event: str, **fields: object) -> None:
            captured.append(str(fields))

        def warning(self, _event: str, **fields: object) -> None:
            captured.append(str(fields))

        def info(self, _event: str, **fields: object) -> None:
            return None

    service = MemoryExtractService(
        harness=object(),  # type: ignore[arg-type]
        memory_keeper=object(),  # type: ignore[arg-type]
        memory_port=object(),  # type: ignore[arg-type]
        memory_persistence=object(),  # type: ignore[arg-type]
        job_queue=_Queue(),  # type: ignore[arg-type]
    )
    exc = _leaky_validation_error()

    async def _boom(_job: object, _job_id: object) -> None:
        raise exc

    monkeypatch.setattr(service, "_process_with_lease", _boom)
    monkeypatch.setattr(memory_extract, "logger", _Logger())

    record = ExtractJobRecord(id=uuid4(), thread_id="repro", task_id="repro")
    await service._run_claimed(record)

    assert captured
    joined = "\n".join(captured)
    assert _AWS_FRAGMENT not in joined
    assert _QUOTE_FRAGMENT not in joined
