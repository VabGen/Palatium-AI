"""Structlog processor redacts string values before render."""

from __future__ import annotations

from palatium_ai.core.logging.processors import redact_observability_strings
from palatium_ai.core.logging.redact import redact_secrets


def test_logger_processor_redacts_token_in_kwarg() -> None:
    event = {
        "event": "x",
        "note": "sk-abc123456789012345",
        "count": 1,
    }
    out = redact_observability_strings(None, "info", event)  # type: ignore[arg-type]
    assert out["note"] == "<token>"
    assert out["count"] == 1
    assert "sk-" not in str(out)


def test_identifier_fields_are_join_keys_not_pii() -> None:
    """`trace_id` ↔ `turn_id` ↔ `task_id` is how a turn bundle finds its own lines."""
    event = {
        "event": "turn.hops",
        "trace_id": "80ed200aae6042aeb495b20fc6f3bb49",
        "turn_id": "31143920-9965-42c6-914e-99dbedec11fd",
        "task_id": "12345678-1234-1234-1234-123456789012",
        "attachment_id": "user-c8040a14-1f36-48ac-ab44-1d1628137b69",
        "hitl_id": "hitl_e08f12c3f0a94b0e8f6f1e5d3c2b1a09",
    }
    out = redact_observability_strings(None, "info", event)  # type: ignore[arg-type]

    for key in ("trace_id", "turn_id", "task_id", "attachment_id", "hitl_id"):
        assert out[key] == event[key], key


def test_a_field_that_merely_ends_in_id_is_not_exempt() -> None:
    """УНП is a PII class, not a join key — the rule is semantic, not a suffix."""
    out = redact_observability_strings(
        None,  # type: ignore[arg-type]
        "info",
        {"event": "x", "tax_id": "123456789", "note": "тел +375291234567"},
    )

    assert out["tax_id"] == "<unp>"
    assert out["note"] == "тел <phone>"


def test_nested_payload_content_is_redacted() -> None:
    """The redactor walks the whole event: a ``payload`` dict is not a place to hide a phone.

    C2: only top-level string values were cleaned, so ``payload.note`` reached the log
    verbatim while the top-level id beside it was mangled. Both halves are one defect.
    """
    event = {
        "event": "tool.call",
        "payload": {
            "task_id": "64031279-5966-42c6-914e-99dbedec11fd",
            "note": "тел +375291234567",
            "items": [{"contact": "ivan@example.com"}],
        },
    }
    out = redact_observability_strings(None, "info", event)  # type: ignore[arg-type]

    payload = out["payload"]
    assert isinstance(payload, dict)
    assert payload["task_id"] == "64031279-5966-42c6-914e-99dbedec11fd", "a nested join key stays byte-identical"
    assert payload["note"] == "тел <phone>"
    assert payload["items"] == [{"contact": "<email>"}]
    assert event["payload"]["note"] == "тел +375291234567", "the caller's event is not mutated"


def test_identifiers_survive_the_real_processor_chain() -> None:
    """`setup_logging` order is secrets → PII; the turn line must come out joinable."""
    event = {
        "event": "agent.turn.hops",
        "trace_id": "80ed200aae6042aeb495b20fc6f3bb49",
        "turn_id": "31143920-9965-42c6-914e-99dbedec11fd",
        "session_id": "12345678-1234-1234-1234-123456789012",
        "note": "+375291234567",
    }
    out = redact_observability_strings(None, "info", redact_secrets(None, "info", dict(event)))  # type: ignore[arg-type]

    assert out["trace_id"] == event["trace_id"]
    assert out["turn_id"] == event["turn_id"]
    assert out["session_id"] == event["session_id"]
    assert out["note"] == "<phone>"
