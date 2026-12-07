# mcp_servers/edms/edms_adapter/tools/get_document_process_summary.py

"""Tool: get_document_process_summary — GET api/document/{id}/bpmn (whitelist)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import summarize_process_activity
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS


async def get_document_process_summary(document_id: str) -> dict[str, Any]:
    """Whitelisted BPMN activity/incident summary (no xml / conditionCatalog)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    params: dict[str, object] = {"document_id": doc_id}
    audit_tool_call(tool="get_document_process_summary", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")

    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_document_process_summary",
            "document_id": doc_id,
            "process": {
                "activities": [{"activity_id": "UserTask_1", "activity_type": "userTask"}],
                "incidents": [],
                "history": ["UserTask_1"],
                "has_xml": False,
            },
            "next_steps": ["get_document", "list_document_tasks"],
        }
        audit_tool_call(tool="get_document_process_summary", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).get_process_activity(bearer_token=token, document_id=doc_id)
        process = summarize_process_activity(raw, title_max_chars=cfg.title_max_chars)
        payload = {
            "stub": False,
            "tool": "get_document_process_summary",
            "document_id": doc_id,
            "process": process,
            "next_steps": ["get_document", "list_document_tasks", "list_related_documents"],
        }
        audit_tool_call(tool="get_document_process_summary", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(
            tool="get_document_process_summary",
            principal="user",
            params=params,
            outcome=exc.code,
        )
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
