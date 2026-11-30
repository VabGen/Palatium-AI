# src/palatium_ai/core/logging/processors.py

"""Structlog processors."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import logging

    from structlog.types import EventDict

from palatium_ai.core.observability.redaction import redact

from .context import session_id_var, trace_id_var, turn_id_var, user_id_var


def add_context_vars(logger: logging.Logger, method_name: str, event_dict: EventDict) -> EventDict:
    """Add trace_id and optional user/session/turn from context vars."""
    trace_id = trace_id_var.get()
    if trace_id:
        event_dict["trace_id"] = trace_id
    uid = user_id_var.get()
    if uid:
        event_dict["user_id"] = uid
    sid = session_id_var.get()
    if sid:
        event_dict["session_id"] = sid
    turn_id = turn_id_var.get()
    if turn_id:
        event_dict.setdefault("turn_id", turn_id)
    return event_dict


def add_timestamp(logger: logging.Logger, method_name: str, event_dict: EventDict) -> EventDict:
    """Add ISO timestamp (+ ``ts`` alias for W8.1 agent log schema)."""
    stamp = datetime.now(UTC).isoformat()
    event_dict["timestamp"] = stamp
    event_dict.setdefault("ts", stamp)
    return event_dict


def normalize_agent_schema(
    _logger: logging.Logger,
    _method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Best-effort W8.1 field aliases — does not invent a second logging stack."""
    from palatium_ai.core.logging.agent_schema import normalize_agent_log_fields

    return normalize_agent_log_fields(dict(event_dict))


#: Fields whose value is a join key, not user data: ``trace_id`` ↔ ``turn_id`` ↔
#: ``task_id`` is how a turn bundle finds its own lines (SPEC-006 §5), and masking one
#: splits a turn into two half-logs while protecting nothing — an identifier is opaque.
#: The rule is semantic, not a ``*_id`` suffix: ``tax_id`` is a PII *class* (УНП), and a
#: name that merely ends in ``id`` is not licence to leak it.
_IDENTIFIER_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "trace_id",
        "turn_id",
        "run_id",
        "task_id",
        "session_id",
        "thread_id",
        "user_id",
        "attachment_id",
        "message_id",
        "event_id",
        "span_id",
        "parent_span_id",
        "hitl_id",
        "claim_id",
        "job_id",
        "outbox_id",
        "blob_id",
    }
)


#: Same bound as ``redact_secrets``: a cyclic payload must not hang the handler.
_MAX_REDACT_DEPTH: Final = 8


def redact_observability_strings(
    _logger: logging.Logger,
    _method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """PII/token redact on the whole event after enrichment, before renderer.

    The event is walked, not just its top level (C2): a ``payload`` dict reached the log
    verbatim, so a phone inside it was never masked while the id beside it was mangled.
    Depth is capped like ``redact_secrets`` — a cyclic event must not hang the handler.
    """
    return {key: _redact_field(str(key), value, depth=0) for key, value in event_dict.items()}


def _redact_field(key: str, value: object, *, depth: int) -> object:
    if key in _IDENTIFIER_FIELDS:
        return value
    if isinstance(value, str):
        return redact(value)
    if depth >= _MAX_REDACT_DEPTH:
        return value
    if isinstance(value, dict):
        return {inner: _redact_field(str(inner), item, depth=depth + 1) for inner, item in value.items()}
    if isinstance(value, list):
        return [_redact_field(key, item, depth=depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_field(key, item, depth=depth + 1) for item in value)
    return value
