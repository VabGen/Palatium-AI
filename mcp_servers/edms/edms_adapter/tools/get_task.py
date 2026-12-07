# mcp_servers/edms/edms_adapter/tools/get_task.py

"""Tool: get_task — document-scoped task card (SoT TaskDocumentController)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_optional_bool
from mcp_servers.edms.edms_adapter.client.normalize import summarize_permission_ops, summarize_task_card
from mcp_servers.edms.edms_adapter.client.tasks import TasksClient
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_DOCUMENT_ID_MAX_CHARS, EDMS_FILTER_ID_MAX_CHARS


async def get_task(
    document_id: str,
    task_id: str,
    include_permissions: str = "",
) -> dict[str, Any]:
    """Fetch one SED task under a document (executors hardcoded; optional /all ops)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    tid = task_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    want_perms = parse_optional_bool(include_permissions, field_name="include_permissions") is True
    params: dict[str, object] = {
        "document_id": doc_id,
        "task_id": tid,
        "include_permissions": include_permissions,
    }
    audit_tool_call(tool="get_task", principal="mcp", params=params, outcome="start")
    if not doc_id or not tid:
        raise ValueError("document_id and task_id are required")
    if any(ch in doc_id or ch in tid for ch in "*?"):
        raise ValueError("ids must be exact (no wildcards)")

    if not cfg.live:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "get_task",
            "document_id": doc_id,
            "task_id": tid,
            "task": {
                "task_id": tid,
                "document_id": doc_id,
                "text": f"Stub task {tid}",
                "status": "ON_EXECUTION",
                "executors": [{"employee_id": "stub-emp", "display_name": "Stub executor"}],
            },
            "next_steps": ["get_document", "search_tasks", "search_documents"],
        }
        if want_perms:
            payload["allowed_operations"] = ["TASK_READ", "TASK_EXECUTE"]
        audit_tool_call(tool="get_task", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        client = TasksClient(transport)
        permission_ops: list[str] = []
        if want_perms:
            bundle = await client.get_by_id_all(
                bearer_token=token,
                document_id=doc_id,
                task_id=tid,
            )
            raw_task = bundle.get("task") if isinstance(bundle, dict) else None
            if not isinstance(raw_task, dict):
                raw_task = bundle if isinstance(bundle, dict) else {}
            permission_ops = summarize_permission_ops(bundle.get("permissions") if isinstance(bundle, dict) else None)
        else:
            raw_task = await client.get_by_id(
                bearer_token=token,
                document_id=doc_id,
                task_id=tid,
            )
        payload = {
            "stub": False,
            "tool": "get_task",
            "document_id": doc_id,
            "task_id": tid,
            "task": summarize_task_card(
                raw_task,
                task_id=tid,
                document_id=doc_id,
                title_max_chars=cfg.title_max_chars,
            ),
            "next_steps": ["get_document", "search_tasks", "search_documents"],
        }
        if want_perms:
            payload["allowed_operations"] = permission_ops
        audit_tool_call(tool="get_task", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_task", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
