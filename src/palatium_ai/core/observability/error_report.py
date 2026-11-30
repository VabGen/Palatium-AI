# src/palatium_ai/core/observability/error_report.py

"""Error text that is safe to persist: a closed code, never ``str(exc)`` by default.

Why this exists
---------------
``str(ValidationError)`` renders the offending value::

    [type=string_type, input_value={'credential': 'AKIAIOSFO...', 'quote': '...'}, ...]

Two sinks outlive the request that produced the error — the durable column
``memory.extract_jobs.last_error`` and the CLI stderr of the consolidation jobs — so that
rendering is a retention of secrets and of user text, which ``020`` forbids. The rule here
is the opposite of convenience: **the default carries no message at all**.

Contract
--------
* ``ErrorCode`` is a closed ``Literal``. A code field cannot become a text channel by
  passing a free-form string, and a new failure class is a deliberate edit here.
* ``sanitize_error(exc)`` (``detail="none"``) returns the code only.
* ``detail="type"`` adds the exception's class name — stable, non-user-controlled.
* ``detail="text"`` adds a *value-free* message: for ``ValidationError`` the fields come
  from ``errors(include_input=False)``, so ``input_value`` is never formatted; any other
  exception goes through ``redact`` (tokens, paths, PII) first. It is a debug mode, not a
  sink default, because only the caller knows the message is safe.
* ``max_len`` is one number for every mode: the returned string never exceeds it.

Limit of ``detail="text"`` (known, deliberate — no caller in ``src/`` uses it)
-----------------------------------------------------------------------------
``redact`` masks *personal* data (phone, card, e-mail, identifiers), not *credentials*: a
provider message like ``429 on key sk-live-…``, ``Authorization: Bearer eyJ…`` or a DSN
``postgresql://user:pass@host/db`` passes through unchanged. The ``ValidationError`` branch
is safe by construction (pydantic never formats ``input_value``), the free-text branch is
only as safe as the caller's judgement. Every sink in this repository therefore uses
``detail="none"`` (durable columns) or ``detail="type"`` (operator logs), and a new
``detail="text"`` call site is a reviewed decision, not a convenience — enforced by
``tests/unit/test_error_report_text_mode_gate.py``, which scans the call sites in ``src/``
(a docstring cannot stop the next debug log; an AST gate can refuse it).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, get_args

from pydantic import ValidationError

from palatium_ai.core.exceptions import (
    AgentExecutionError,
    ClarifyError,
    DatabaseUnavailableError,
    ToolNotAllowedError,
)
from palatium_ai.core.observability.redaction import redact

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Closed set. Ordered by how often operators meet it, not by severity.
ErrorCode = Literal[
    "validation",
    "db_unavailable",
    "network",
    "timeout",
    "llm",
    "policy",
    "io",
    "unknown",
]

DEFAULT_ERROR_MAX_LEN = 200

Detail = Literal["none", "type", "text"]

_NO_MESSAGE = frozenset(get_args(ErrorCode))

#: Type table, narrowest first: ``TimeoutError`` is an ``OSError``, ``ValidationError`` is a
#: ``ValueError``, so a dict keyed by exact type would miss both.
_TYPE_CODES: tuple[tuple[type[BaseException], ErrorCode], ...] = (
    (ValidationError, "validation"),
    (DatabaseUnavailableError, "db_unavailable"),
    (ToolNotAllowedError, "policy"),
    (ClarifyError, "policy"),
    (AgentExecutionError, "llm"),
    (TimeoutError, "timeout"),
    (OSError, "io"),
    (ValueError, "validation"),
)

#: Library errors are matched by module so ``core`` does not import driver packages (layer
#: gate 000): the module name is a string, not a dependency.
_MODULE_CODES: dict[str, ErrorCode] = {
    "sqlalchemy": "db_unavailable",
    "asyncpg": "db_unavailable",
    "psycopg": "db_unavailable",
    "psycopg2": "db_unavailable",
    "httpx": "network",
    "httpcore": "network",
    "aiohttp": "network",
    "requests": "network",
    "openai": "llm",
    "anthropic": "llm",
    "litellm": "llm",
}


def error_code_for(exc: BaseException) -> ErrorCode:
    """Classify by exception *type*, never by message text.

    Type is the only thing about an exception that no user, model or document can rewrite,
    so it is the only input a closed code may depend on. Unknown types collapse to
    ``"unknown"`` instead of a new code being invented at a call site.
    """
    for exc_type, code in _TYPE_CODES:
        if isinstance(exc, exc_type):
            return code
    return _MODULE_CODES.get(type(exc).__module__.split(".", 1)[0], "unknown")


def _safe_message(exc: BaseException) -> str:
    """Message text with user values removed (blank when nothing safe is left)."""
    if isinstance(exc, ValidationError):
        return _validation_message(exc)
    return redact(str(exc)) or ""


def _validation_message(exc: ValidationError) -> str:
    """``field: message`` lines from pydantic, without ``input_value`` and without URLs.

    ``include_input=False`` is the whole point of not calling ``str(exc)``: pydantic would
    render the offending value (a secret, a user quote) in its default representation.
    """
    parts: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        loc = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "")).strip()
        if loc and message:
            parts.append(f"{loc}: {message}")
        elif message:
            parts.append(message)
    return redact("; ".join(parts)) or ""


def sanitize_error(
    exc: BaseException,
    *,
    detail: Detail = "none",
    max_len: int = DEFAULT_ERROR_MAX_LEN,
) -> str:
    """Render ``exc`` for a durable sink or a log: code first, text only on request."""
    if max_len < 1:
        msg = "max_len must be positive"
        raise ValueError(msg)
    code = error_code_for(exc)
    if code not in _NO_MESSAGE:  # pragma: no cover - closed Literal, kept as a tripwire
        code = "unknown"
    if detail == "none":
        return code[:max_len]
    if detail == "type":
        return f"{code}:{type(exc).__name__}"[:max_len]
    message = _safe_message(exc)
    if not message:
        return f"{code}:{type(exc).__name__}"[:max_len]
    return f"{code}:{message}"[:max_len]


def error_codes() -> Iterable[str]:
    """The closed set, for tests and docs that must not re-type it."""
    return _NO_MESSAGE


__all__ = [
    "DEFAULT_ERROR_MAX_LEN",
    "Detail",
    "ErrorCode",
    "error_code_for",
    "error_codes",
    "sanitize_error",
]
