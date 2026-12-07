# tests/unit/test_turn_refusal_tokens.py

"""A turn refusal is drawn inside the assistant's bubble — it owes the catalog (F29).

``_map_runtime_error`` used to answer with ``str(exc)``. On the turn path that string is
not a log line: ``ChatShell`` stores it as the assistant message's ``error`` and the bubble
renders it. So a missing attachment id arrived as ``attachment not found: 3f2a…``, an
exhausted daily budget as ``Daily cost budget exceeded for 'acme-org': spent=0.4213
budget=0.2`` (tenant key + internal figures) and a stopped platform as ``Platform kill
switch is engaged`` — English infrastructure text where the answer goes.

The pins are: the status comes from the exception **type**, the body is a token from the
closed vocabulary, and nothing from ``str(exc)`` reaches the client.
"""

from __future__ import annotations

import logging

from typing import Final
from uuid import uuid4

import pytest

from fastapi import status

from palatium_ai.application.services.cost_budget import CostBudgetExceededError
from palatium_ai.application.services.kill_switch import KillSwitchEngagedError
from palatium_ai.domain.attachments.errors import (
    AttachmentIntakeRejectedError,
    AttachmentNotFoundError,
    AttachmentNotUsableError,
    AttachmentThreadRequiredError,
)
from palatium_ai.domain.policies.turn_input import (
    EMPTY_TURN_TEXT,
    LONG_ASK_NEEDS_ATTACHMENT,
    EmptyTurnInputError,
    LongAskNeedsAttachmentError,
)
from palatium_ai.domain.sessions.errors import SessionOwnershipError
from palatium_ai.presentation.api.refusal_reasons import (
    ATTACHMENT_NOT_FOUND,
    ATTACHMENT_NOT_USABLE,
    ATTACHMENT_REFUSED,
    ATTACHMENT_THREAD_REQUIRED,
    REFUSAL_REASONS,
    SESSION_ACCESS_DENIED,
    TURN_BLOCKED_BY_KILL_SWITCH,
    TURN_COST_BUDGET_EXCEEDED,
)
from palatium_ai.presentation.api.routers.intents import _map_runtime_error

_ATTACHMENT_ID: Final = uuid4()


def _cases() -> tuple[tuple[Exception, int, str], ...]:
    return (
        (
            KillSwitchEngagedError("Platform kill switch is engaged"),
            status.HTTP_503_SERVICE_UNAVAILABLE,
            TURN_BLOCKED_BY_KILL_SWITCH,
        ),
        (
            CostBudgetExceededError("Daily cost budget exceeded for 'acme-org': spent=0.421300 budget=0.200000"),
            status.HTTP_402_PAYMENT_REQUIRED,
            TURN_COST_BUDGET_EXCEEDED,
        ),
        (SessionOwnershipError("Not allowed to access this session"), status.HTTP_403_FORBIDDEN, SESSION_ACCESS_DENIED),
        (AttachmentNotFoundError(_ATTACHMENT_ID), status.HTTP_404_NOT_FOUND, ATTACHMENT_NOT_FOUND),
        (
            AttachmentNotUsableError(_ATTACHMENT_ID, state="quarantined"),
            status.HTTP_409_CONFLICT,
            ATTACHMENT_NOT_USABLE,
        ),
        (AttachmentThreadRequiredError(), status.HTTP_422_UNPROCESSABLE_CONTENT, ATTACHMENT_THREAD_REQUIRED),
        (AttachmentIntakeRejectedError("size_exceeded", filename="a.exe"), status.HTTP_400_BAD_REQUEST, ATTACHMENT_REFUSED),
        (EmptyTurnInputError(), status.HTTP_422_UNPROCESSABLE_CONTENT, EMPTY_TURN_TEXT),
        (
            LongAskNeedsAttachmentError(),
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            LONG_ASK_NEEDS_ATTACHMENT,
        ),
    )


@pytest.mark.parametrize("exc,expected_status,expected_code", _cases())
def test_the_status_is_the_type_and_the_body_is_the_token(exc: Exception, expected_status: int, expected_code: str) -> None:
    mapped = _map_runtime_error(exc)
    assert mapped.status_code == expected_status
    assert mapped.detail == expected_code


@pytest.mark.parametrize("exc,expected_status,expected_code", _cases())
def test_no_prose_from_the_exception_reaches_the_client(exc: Exception, expected_status: int, expected_code: str) -> None:
    """The concrete leak the tokens close: identifiers, figures and state names."""
    del expected_status
    detail = str(_map_runtime_error(exc).detail)
    if not isinstance(exc, (EmptyTurnInputError, LongAskNeedsAttachmentError)):
        # These refusals' messages *are* their codes (F27, 2026-12-07), so they are the
        # cases where ``str(exc)`` may equal the detail — the assertion would be tautological.
        assert str(exc) not in detail
    assert " " not in detail
    assert str(_ATTACHMENT_ID) not in detail
    assert "spent=" not in detail
    assert "acme-org" not in detail
    assert "quarantined" not in detail
    assert detail == expected_code


@pytest.mark.parametrize("exc,expected_status,expected_code", _cases())
def test_every_emitted_code_is_in_the_closed_vocabulary(exc: Exception, expected_status: int, expected_code: str) -> None:
    del expected_status
    assert str(_map_runtime_error(exc).detail) in REFUSAL_REASONS


def test_a_reworded_refusal_keeps_its_status() -> None:
    """Guard against bringing a prose-based decision back (the F28 defect)."""
    reworded = SessionOwnershipError("совсем другой текст отказа")
    assert _map_runtime_error(reworded).status_code == status.HTTP_403_FORBIDDEN


def test_a_budget_refusal_without_prose_still_maps() -> None:
    """The class carries the meaning; the message is decoration."""
    assert _map_runtime_error(CostBudgetExceededError()).detail == TURN_COST_BUDGET_EXCEEDED


def test_an_unknown_error_is_not_swallowed() -> None:
    """Only the declared classes are translated; everything else keeps its traceback."""
    with pytest.raises(RuntimeError):
        _map_runtime_error(RuntimeError("boom"))


def test_the_refusal_is_logged_with_its_operator_reason(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """The prose is not thrown away: the operator still sees what happened.

    structlog's destination depends on the bootstrap a suite run happens to perform
    (stdlib ``logging`` in the full run, stdout when the module is imported bare), so both
    sinks are read. The assertion is on the union, not on the transport.
    """
    with caplog.at_level(logging.INFO):
        mapped = _map_runtime_error(CostBudgetExceededError("Daily cost budget exceeded for 'acme-org': spent=0.421300"))
    assert mapped.detail == TURN_COST_BUDGET_EXCEEDED
    captured = capsys.readouterr()
    text = "\n".join([captured.out, captured.err, *(record.getMessage() for record in caplog.records)])
    assert TURN_COST_BUDGET_EXCEEDED in text
    assert "acme-org" in text
