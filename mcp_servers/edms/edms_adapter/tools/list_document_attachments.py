# mcp_servers/edms/edms_adapter/tools/list_document_attachments.py

"""Tool: list_document_attachments — metadata list by document_id (no bytes/OCR)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import normalize_attachment_hits
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS


async def list_document_attachments(document_id: str) -> dict[str, Any]:
    """List SED attachments for one document (ids/names only)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    params: dict[str, object] = {"document_id": doc_id}
    audit_tool_call(tool="list_document_attachments", principal="mcp", params=params, outcome="start")

    if not doc_id or "*" in doc_id or "?" in doc_id:
        return as_tool_error(
            EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents / get_document",
            )
        )

    if not cfg.live:
        return _stub_list(doc_id=doc_id, params=params, max_hits=cfg.max_hits)

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).list_attachments(
            bearer_token=token,
            document_id=doc_id,
        )
        attachments = normalize_attachment_hits(
            raw,
            limit=cfg.max_hits,
            title_max_chars=cfg.title_max_chars,
        )
        total = len(raw) if isinstance(raw, list) else len(attachments)
        payload = {
            "stub": False,
            "tool": "list_document_attachments",
            "document_id": doc_id,
            "attachments": attachments,
            "hits": attachments,
            "total": total,
            "returned": len(attachments),
            "truncated": total > len(attachments),
            "max_hits": cfg.max_hits,
            "next_steps": ["get_document"] if attachments else ["get_document", "search_documents"],
        }
        audit_tool_call(
            tool="list_document_attachments",
            principal="user",
            params=params,
            outcome="ok",
        )
        return payload
    except EdmsClientError as exc:
        audit_tool_call(
            tool="list_document_attachments",
            principal="user",
            params=params,
            outcome=exc.code,
        )
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _stub_list(*, doc_id: str, params: dict[str, object], max_hits: int) -> dict[str, Any]:
    if doc_id in {"__missing__", "__empty__"}:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "list_document_attachments",
            "document_id": doc_id,
            "attachments": [],
            "hits": [],
            "total": 0,
            "returned": 0,
            "truncated": False,
            "max_hits": max_hits,
            "next_steps": ["get_document", "search_documents"],
        }
        audit_tool_call(
            tool="list_document_attachments",
            principal="stub",
            params=params,
            outcome="empty",
        )
        return payload
    attachments = [
        {
            "attachment_id": "stub-att-1",
            "name": "stub-file.pdf",
            "size": 1024,
            "type": "MAIN_ATTACHMENT",
        },
    ][:max_hits]
    payload = {
        "stub": True,
        "tool": "list_document_attachments",
        "document_id": doc_id,
        "attachments": attachments,
        "hits": attachments,
        "total": len(attachments),
        "returned": len(attachments),
        "truncated": False,
        "max_hits": max_hits,
        "next_steps": ["get_document"],
    }
    audit_tool_call(tool="list_document_attachments", principal="stub", params=params, outcome="ok")
    return payload
