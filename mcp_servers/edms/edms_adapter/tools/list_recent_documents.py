# mcp_servers/edms/edms_adapter/tools/list_recent_documents.py

"""Tool: list_recent_documents — GET api/latest-document."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_nonneg_int
from mcp_servers.edms.edms_adapter.client.normalize import summarize_document_card
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport


async def list_recent_documents(size: str = "10") -> dict[str, Any]:
    """List recently opened/tracked documents for the user (latest-document)."""
    cfg = config()
    limit = parse_nonneg_int(size, default=10, field_name="size")
    limit = max(1, min(limit, 20))
    params: dict[str, object] = {"size": str(limit)}
    audit_tool_call(tool="list_recent_documents", principal="mcp", params=params, outcome="start")

    if not cfg.live:
        hits = [
            {
                "document_id": "stub-doc-1",
                "title": "Stub recent document",
                "opened_at": "2026-01-01T00:00:00Z",
            }
        ][:limit]
        payload = {
            "stub": True,
            "tool": "list_recent_documents",
            "hits": hits,
            "returned": len(hits),
            "truncated": False,
            "next_steps": ["get_document", "search_documents"],
        }
        audit_tool_call(tool="list_recent_documents", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).list_latest_documents(bearer_token=token)
        hits: list[dict[str, Any]] = []
        items = raw if isinstance(raw, list) else []
        for item in items[:limit]:
            if not isinstance(item, dict):
                continue
            doc = item.get("document")
            if not isinstance(doc, dict):
                continue
            doc_id = str(doc.get("id") or "")
            if not doc_id:
                continue
            card = summarize_document_card(
                doc,
                document_id=doc_id,
                title_max_chars=cfg.title_max_chars,
                include_dates=True,
            )
            opened = item.get("date")
            if opened is not None:
                card["opened_at"] = str(opened)
            hits.append(card)
        payload = {
            "stub": False,
            "tool": "list_recent_documents",
            "hits": hits,
            "returned": len(hits),
            "truncated": len(items) > len(hits),
            "next_steps": ["get_document", "search_documents"],
        }
        audit_tool_call(tool="list_recent_documents", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_recent_documents", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
