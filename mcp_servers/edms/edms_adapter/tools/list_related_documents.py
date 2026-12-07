# mcp_servers/edms/edms_adapter/tools/list_related_documents.py

"""Tool: list_related_documents — GET api/document-link/{documentId}."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import normalize_related_document_hits
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS

_MAX = 40


async def list_related_documents(document_id: str) -> dict[str, Any]:
    """List linked/related documents; hydrate each via get_document."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    params: dict[str, object] = {"document_id": doc_id}
    audit_tool_call(tool="list_related_documents", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")

    if not cfg.live:
        hits = [
            {
                "document_id": "stub-related-1",
                "title": f"Stub related to {doc_id}",
                "link_type": "RELATED",
            }
        ]
        payload = {
            "stub": True,
            "tool": "list_related_documents",
            "document_id": doc_id,
            "hits": hits,
            "returned": 1,
            "truncated": False,
            "next_steps": ["get_document", "list_document_tasks"],
            "hydrate_hint": "Call get_document(document_id) for each related hit.",
        }
        audit_tool_call(tool="list_related_documents", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).list_related_documents(bearer_token=token, document_id=doc_id)
        hits = normalize_related_document_hits(raw, limit=_MAX, title_max_chars=cfg.title_max_chars)
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "list_related_documents",
            "document_id": doc_id,
            "hits": hits,
            "returned": len(hits),
            "truncated": len(hits) >= _MAX,
            "next_steps": (["get_document", "list_document_tasks"] if hits else ["get_document", "search_documents"]),
        }
        if hits:
            payload["hydrate_hint"] = "Call get_document(document_id) for each related hit."
        audit_tool_call(tool="list_related_documents", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_related_documents", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
