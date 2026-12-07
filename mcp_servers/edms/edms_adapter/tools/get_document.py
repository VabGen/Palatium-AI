# mcp_servers/edms/edms_adapter/tools/get_document.py

"""Tool: get_document — whitelisted card (+ optional dates/permissions)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_optional_bool
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_FORBIDDEN_DOCUMENT_ID,
    STUB_MISSING_DOCUMENT_ID,
    summarize_attachments_brief,
    summarize_document_card,
    summarize_permission_ops,
)
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS


async def get_document(
    document_id: str,
    include_dates: str = "",
    include_permissions: str = "",
) -> dict[str, Any]:
    """Fetch one EDMS document card by exact id (W7 whitelist)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    want_dates = parse_optional_bool(include_dates, field_name="include_dates") is True
    want_perms = parse_optional_bool(include_permissions, field_name="include_permissions") is True
    params: dict[str, object] = {
        "document_id": doc_id,
        "include_dates": include_dates,
        "include_permissions": include_permissions,
    }
    audit_tool_call(tool="get_document", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")
    if not cfg.live:
        return _stub_get(doc_id=doc_id, params=params, want_dates=want_dates, want_perms=want_perms)

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        client = DocumentsClient(transport)
        permission_ops: list[str] = []
        if want_perms:
            bundle = await client.get_document_all(bearer_token=token, document_id=doc_id)
            raw_doc = bundle.get("document") if isinstance(bundle, dict) else None
            if not isinstance(raw_doc, dict):
                raw_doc = bundle if isinstance(bundle, dict) else {}
            permission_ops = summarize_permission_ops(bundle.get("permission") if isinstance(bundle, dict) else None)
        else:
            raw_doc = await client.get_document(bearer_token=token, document_id=doc_id)
        document = summarize_document_card(
            raw_doc,
            document_id=doc_id,
            title_max_chars=cfg.title_max_chars,
            include_dates=want_dates,
        )
        attachments_summary = summarize_attachments_brief(
            raw_doc if isinstance(raw_doc, dict) else {},
            title_max_chars=cfg.title_max_chars,
        )
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "get_document",
            "document_id": doc_id,
            "document": document,
            "attachments_summary": attachments_summary,
            "next_steps": _document_next_steps(has_attachments=bool(attachments_summary["count"])),
        }
        if want_perms:
            payload["allowed_operations"] = permission_ops
        audit_tool_call(tool="get_document", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_document", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _stub_get(
    *,
    doc_id: str,
    params: dict[str, object],
    want_dates: bool,
    want_perms: bool,
) -> dict[str, Any]:
    """Stub card, or structured deny/missing without inventing a document body."""
    if doc_id == STUB_MISSING_DOCUMENT_ID:
        exc = EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify the id from a prior search/get",
            status_code=404,
        )
        audit_tool_call(tool="get_document", principal="stub", params=params, outcome=exc.code)
        return as_tool_error(exc)
    if doc_id == STUB_FORBIDDEN_DOCUMENT_ID:
        exc = EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Check document/employee permissions in Канцлер",
            status_code=403,
        )
        audit_tool_call(tool="get_document", principal="stub", params=params, outcome=exc.code)
        return as_tool_error(exc)
    document: dict[str, Any] = {
        "document_id": doc_id,
        "title": f"Stub card for {doc_id}",
        "status": "NEW",
        "category": "CONTRACT",
        "reg_number": "STUB-1",
        "document_type": {"id": "1", "name": "Stub type"},
        "correspondent": {"id": "corr-1", "name": "Stub correspondent"},
        "author": {"employee_id": "emp-1", "display_name": "Stub Author"},
    }
    if want_dates:
        document["create_date"] = "2026-01-01T00:00:00Z"
        document["reg_date"] = "2026-01-02T00:00:00Z"
    payload: dict[str, Any] = {
        "stub": True,
        "tool": "get_document",
        "document_id": doc_id,
        "document": document,
        "attachments_summary": {
            "count": 1,
            "items": [{"attachment_id": "stub-att-1", "name": "stub.pdf"}],
            "truncated": False,
        },
        "next_steps": _document_next_steps(has_attachments=True),
    }
    if want_perms:
        payload["allowed_operations"] = ["DOCUMENT_READ", "DOCUMENT_ARCHIVE"]
    audit_tool_call(tool="get_document", principal="stub", params=params, outcome="ok")
    return payload


def _document_next_steps(*, has_attachments: bool) -> list[str]:
    steps = [
        "list_document_attachments",
        "list_document_tasks",
        "list_related_documents",
        "list_document_recipients",
        "list_document_introductions",
        "list_document_additional_documents",
        "list_document_comments",
        "get_document_process_summary",
        "archive_document",
        "search_documents",
    ]
    if has_attachments:
        steps.insert(1, "download_document_attachment")
    return steps
