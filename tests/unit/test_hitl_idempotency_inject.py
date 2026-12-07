# tests/unit/test_hitl_idempotency_inject.py

"""HITL card_id → MCP idempotency_key injection (archive_document and peers)."""

from __future__ import annotations

from palatium_ai.domain.mcp.external_schemas import EDMS_ARCHIVE_DOCUMENT_SCHEMA
from palatium_ai.domain.mcp.hitl_idempotency import inject_hitl_idempotency_key


def test_injects_card_id_when_schema_has_idempotency_key() -> None:
    args: dict[str, object] = {"document_id": "doc-1", "idempotency_key": ""}
    inject_hitl_idempotency_key(
        args,
        resume={"action_id": "approve", "card_id": "card-abc-12345"},
        input_schema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    )
    assert args["idempotency_key"] == "card-abc-12345"


def test_does_not_overwrite_nonempty_key() -> None:
    args: dict[str, object] = {"document_id": "doc-1", "idempotency_key": "caller-key"}
    inject_hitl_idempotency_key(
        args,
        resume={"action_id": "approve", "card_id": "card-abc-12345"},
        input_schema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    )
    assert args["idempotency_key"] == "caller-key"


def test_noop_without_schema_property() -> None:
    args: dict[str, object] = {"document_id": "doc-1"}
    inject_hitl_idempotency_key(
        args,
        resume={"action_id": "approve", "card_id": "card-abc-12345"},
        input_schema={"type": "object", "properties": {"document_id": {"type": "string"}}},
    )
    assert "idempotency_key" not in args


def test_noop_without_card_id() -> None:
    args: dict[str, object] = {"document_id": "doc-1", "idempotency_key": ""}
    inject_hitl_idempotency_key(
        args,
        resume={"action_id": "approve"},
        input_schema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    )
    assert args["idempotency_key"] == ""
