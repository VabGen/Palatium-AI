# mcp_servers/edms/edms_adapter/tools/_document_collection.py

"""Shared stub/live helpers for document-scoped list tools."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS

NormalizeFn = Callable[..., list[dict[str, Any]]]
FetchFn = Callable[[DocumentsClient, str, str], Awaitable[Any]]


async def run_document_collection_tool(
    *,
    tool: str,
    document_id: str,
    normalize: NormalizeFn,
    fetch: FetchFn,
    stub_hits: list[dict[str, Any]],
    next_steps: list[str],
    hydrate_hint: str | None = None,
    limit: int = 40,
) -> dict[str, Any]:
    """Common document-scoped list tool flow (stub / live / errors)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    params: dict[str, object] = {"document_id": doc_id}
    audit_tool_call(tool=tool, principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")

    if not cfg.live:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": tool,
            "document_id": doc_id,
            "hits": stub_hits,
            "returned": len(stub_hits),
            "truncated": False,
            "next_steps": next_steps,
        }
        if hydrate_hint:
            payload["hydrate_hint"] = hydrate_hint
        audit_tool_call(tool=tool, principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await fetch(DocumentsClient(transport), token, doc_id)
        hits = normalize(raw, limit=limit, title_max_chars=cfg.title_max_chars)
        payload = {
            "stub": False,
            "tool": tool,
            "document_id": doc_id,
            "hits": hits,
            "returned": len(hits),
            "truncated": len(hits) >= limit,
            "next_steps": next_steps if hits else ["get_document", *next_steps[:1]],
        }
        if hits and hydrate_hint:
            payload["hydrate_hint"] = hydrate_hint
        audit_tool_call(tool=tool, principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool=tool, principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
