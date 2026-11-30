"""``sanitize_error``: a durable error field must not carry a secret or a user quote.

The red narrative repro lives in ``tests/repro/repro_error_sanitizer_scope.py`` (excluded
from collection). This file is the green contract that CI runs: it asserts the *fixed*
behaviour, so a regression fails a normal gate instead of a file nobody runs.

Why the value leaks at all
-------------------------
Pydantic v2 renders the offending value in ``ValidationError.__str__``::

    [type=string_type, input_value={'credential': 'AKIA…', 'quote': '…'}, …]

``MemoryExtractService._run_claimed`` used to write that string into
``memory.extract_jobs.last_error`` (durable, read by operators) and the consolidation CLI
printed it to stderr. ``sanitize_error`` returns a closed code by default and never formats
``input_value`` even in ``detail="text"``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pydantic import BaseModel, ValidationError

from palatium_ai.core.observability.error_report import (
    ErrorCode,
    error_code_for,
    error_codes,
    sanitize_error,
)

_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
_USER_QUOTE = "цитата пользователя: зарплата 250000, никому не показывать"
#: Pydantic abbreviates the middle of ``input_value``, so the leak is a *fragment* of the
#: credential and the tail of the quote — still a leak, and still what these tests forbid.
_AWS_FRAGMENT = _AWS_KEY[:9]
_QUOTE_FRAGMENT = "показывать"


class _Payload(BaseModel):
    text: str


def _leaky_validation_error() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _Payload.model_validate({"text": {"credential": _AWS_KEY, "quote": _USER_QUOTE}})
    return caught.value


def test_pydantic_really_carries_both_values() -> None:
    """If pydantic stops rendering ``input_value``, the reason for this module changes."""
    text = str(_leaky_validation_error())
    assert _AWS_FRAGMENT in text
    assert _QUOTE_FRAGMENT in text


@pytest.mark.parametrize("detail", ("none", "type", "text"))
def test_no_mode_carries_the_secret_or_the_quote(detail: str) -> None:
    safe = sanitize_error(_leaky_validation_error(), detail=detail)  # type: ignore[arg-type]

    assert safe.startswith("validation")
    assert _AWS_FRAGMENT not in safe
    assert _QUOTE_FRAGMENT not in safe
    assert "зарплата" not in safe


@pytest.mark.parametrize("detail", ("none", "type", "text"))
@pytest.mark.parametrize("max_len", (8, 40, 200))
def test_every_mode_respects_one_max_len(detail: str, max_len: int) -> None:
    safe = sanitize_error(_leaky_validation_error(), detail=detail, max_len=max_len)  # type: ignore[arg-type]

    assert len(safe) <= max_len
    assert _AWS_FRAGMENT not in safe


def test_error_code_is_a_closed_list() -> None:
    """A closed ``Literal``: a code field cannot be turned into a free-form text channel."""
    assert "validation" in str(ErrorCode)
    assert set(error_codes()) == {
        "validation",
        "db_unavailable",
        "network",
        "timeout",
        "llm",
        "policy",
        "io",
        "unknown",
    }
    assert error_code_for(_leaky_validation_error()) == "validation"


def test_code_mapping_is_by_type_not_message() -> None:
    """A message that *claims* to be a DB outage does not change the code."""
    from palatium_ai.core.exceptions import DatabaseUnavailableError, ToolNotAllowedError

    class _NetworkError(Exception):
        pass

    _NetworkError.__module__ = "httpx"

    assert error_code_for(DatabaseUnavailableError(operation="select", retry_after_seconds=3)) == "db_unavailable"
    assert error_code_for(ToolNotAllowedError("t", ("a",))) == "policy"
    assert error_code_for(TimeoutError("slow")) == "timeout"
    assert error_code_for(_NetworkError("db down, try later")) == "network"
    assert error_code_for(FileNotFoundError("nope")) == "io"
    assert error_code_for(ZeroDivisionError("0")) == "unknown"


def _provider_error(name: str, message: str) -> BaseException:
    """A provider exception whose *only* stable, non-user-controlled part is its type.

    Base is ``RuntimeError`` so the CLI's own ``except`` clause (``OSError, RuntimeError,
    SQLAlchemyError, ValueError``) reaches it, exactly like a wrapped provider failure in
    the real job; the module is what classifies it as ``llm``.
    """
    exc_type = type(name, (RuntimeError,), {"__module__": "openai"})
    return exc_type(message)


def _raiser(failure: BaseException) -> object:
    """A drop-in for ``job._run`` that raises ``failure`` (kept out of the loop body)."""

    async def _boom(**_kwargs: object) -> int:
        raise failure

    return _boom


def test_two_llm_failures_share_one_code_and_are_told_apart_by_type() -> None:
    """``llm`` is one code on purpose; ``detail="type"`` keeps the two failure modes apart.

    A quota error and a timeout want different operator actions (raise the limit vs retry
    later), so collapsing both to a bare ``llm`` in the log would make the class useless.
    Neither rendering may carry the message: provider messages quote prompts and keys.
    """
    quota = _provider_error("RateLimitError", f"429 on key {_AWS_KEY}: {_USER_QUOTE}")
    timeout = _provider_error("APITimeoutError", f"read timed out for key {_AWS_KEY}")

    assert error_code_for(quota) == error_code_for(timeout) == "llm"

    typed_quota = sanitize_error(quota, detail="type")
    typed_timeout = sanitize_error(timeout, detail="type")
    assert typed_quota == "llm:RateLimitError"
    assert typed_timeout == "llm:APITimeoutError"
    assert typed_quota != typed_timeout

    for rendered in (typed_quota, typed_timeout):
        assert _AWS_FRAGMENT not in rendered
        assert _QUOTE_FRAGMENT not in rendered

    # The durable form is deliberately identical: a stored column does not need the mode,
    # and the operator log keeps the distinction through ``detail="type"``.
    assert sanitize_error(quota) == sanitize_error(timeout) == "llm"


@pytest.mark.asyncio()
async def test_consolidate_log_distinguishes_two_llm_failures_by_error_type(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Same CLI sink, two provider failures: the log line names the type, never the text."""
    from palatium_ai.jobs import memory_consolidate as job

    class _Engine:
        async def dispose(self) -> None:
            return None

    rendered: list[str] = []
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(memory=SimpleNamespace(promote_batch_limit=8)))
    monkeypatch.setattr(job, "create_session_factory", lambda _settings: (_Engine(), object()))

    for failure in (
        _provider_error("RateLimitError", f"429 key {_AWS_KEY}"),
        _provider_error("APITimeoutError", f"timeout key {_AWS_KEY}"),
    ):
        monkeypatch.setattr(job, "_run", _raiser(failure))
        assert await job._async_main([]) == job.EXIT_RUNTIME_ERROR
        rendered.append(capsys.readouterr().err)

    assert "error: llm:RateLimitError" in rendered[0]
    assert "error: llm:APITimeoutError" in rendered[1]
    assert _AWS_FRAGMENT not in "".join(rendered)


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

    record = ExtractJobRecord(id=uuid4(), thread_id="contract", task_id="contract")
    await service._run_claimed(record)

    assert captured
    joined = "\n".join(captured)
    assert _AWS_FRAGMENT not in joined
    assert _QUOTE_FRAGMENT not in joined
    assert "validation" in joined


@pytest.mark.asyncio()
async def test_consolidate_cli_stderr_carries_a_code_not_the_values(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CronJob sink: ``error: …`` on stderr must not be ``f"error: {exc}"``."""
    from palatium_ai.jobs import memory_consolidate as job

    class _Engine:
        async def dispose(self) -> None:
            return None

    async def _boom(**_kwargs: object) -> int:
        raise _leaky_validation_error()

    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(memory=SimpleNamespace(promote_batch_limit=8)))
    monkeypatch.setattr(job, "create_session_factory", lambda _settings: (_Engine(), object()))
    monkeypatch.setattr(job, "_run", _boom)

    code = await job._async_main([])
    output = capsys.readouterr()
    joined = output.out + output.err

    assert code == job.EXIT_RUNTIME_ERROR
    assert "error: validation" in joined
    assert _AWS_FRAGMENT not in joined
    assert _QUOTE_FRAGMENT not in joined
