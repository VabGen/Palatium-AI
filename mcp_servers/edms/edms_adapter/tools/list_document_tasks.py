# mcp_servers/edms/edms_adapter/tools/list_document_tasks.py

"""Tool: list_document_tasks — GET api/document/{id}/task."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import normalize_task_hits
from mcp_servers.edms.edms_adapter.client.tasks import TasksClient
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS

_MAX = 50


async def list_document_tasks(document_id: str) -> dict[str, Any]:
    """List all tasks/поручения on one document; hydrate via get_task."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    params: dict[str, object] = {"document_id": doc_id}
    audit_tool_call(tool="list_document_tasks", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")

    if not cfg.live:
        hits = [
            {
                "task_id": "stub-task-1",
                "text": f"Stub task on {doc_id}",
                "status": "ON_EXECUTION",
                "document_id": doc_id,
            }
        ]
        payload = {
            "stub": True,
            "tool": "list_document_tasks",
            "document_id": doc_id,
            "hits": hits,
            "returned": 1,
            "truncated": False,
            "next_steps": ["get_task", "get_document", "search_tasks"],
            "hydrate_hint": "Call get_task(document_id, task_id) for each hit.",
        }
        audit_tool_call(tool="list_document_tasks", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await TasksClient(transport).list_for_document(bearer_token=token, document_id=doc_id)
        hits = normalize_task_hits(raw, limit=_MAX, title_max_chars=cfg.title_max_chars)
        for hit in hits:
            hit.setdefault("document_id", doc_id)
        payload = {
            "stub": False,
            "tool": "list_document_tasks",
            "document_id": doc_id,
            "hits": hits,
            "returned": len(hits),
            "truncated": len(hits) >= _MAX,
            "next_steps": (["get_task", "get_document", "search_tasks"] if hits else ["get_document", "search_tasks"]),
        }
        if hits:
            payload["hydrate_hint"] = "Call get_task(document_id, task_id) for each hit."
        audit_tool_call(tool="list_document_tasks", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_document_tasks", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
