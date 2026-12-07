# mcp_servers/edms/edms_adapter/tools/get_my_work_stats.py

"""Tool: get_my_work_stats — home widget execution stats (document|task)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.tasks import TasksClient
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_DOC_SCOPES = frozenset({"executor", "control", "author", "smdo"})
_TASK_SCOPES = frozenset({"executor", "control", "author"})


async def get_my_work_stats(scope: str = "executor", entity: str = "document") -> dict[str, Any]:
    """Return {work, limited, expire} for current user digest (document or task)."""
    cfg = config()
    scope_norm = (scope or "executor").strip().lower()
    entity_norm = (entity or "document").strip().lower()
    params: dict[str, object] = {"scope": scope_norm, "entity": entity_norm}
    audit_tool_call(tool="get_my_work_stats", principal="mcp", params=params, outcome="start")
    if entity_norm not in {"document", "task"}:
        return as_tool_error(
            EdmsClientError(
                code="invalid_stats_entity",
                message=f"Unknown entity={entity!r}",
                hint="Use document|task",
            )
        )
    allowed = _DOC_SCOPES if entity_norm == "document" else _TASK_SCOPES
    if scope_norm not in allowed:
        hint = (
            "Use executor|control|author|smdo"
            if entity_norm == "document"
            else "Use executor|control|author (task entity has no smdo)"
        )
        return as_tool_error(
            EdmsClientError(
                code="invalid_stats_scope",
                message=f"Unknown scope={scope!r} for entity={entity_norm}",
                hint=hint,
            )
        )

    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_my_work_stats",
            "scope": scope_norm,
            "entity": entity_norm,
            "stats": {"work": 2, "limited": 1, "expire": 0},
            "next_steps": ["search_documents", "search_tasks", "get_my_queue_counts", "list_document_facets"],
        }
        audit_tool_call(tool="get_my_work_stats", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        if entity_norm == "task":
            raw = await TasksClient(transport).my_work_stats(bearer_token=token, scope=scope_norm)
        else:
            raw = await DocumentsClient(transport).my_work_stats(bearer_token=token, scope=scope_norm)
        stats = {"work": None, "limited": None, "expire": None}
        if isinstance(raw, dict):
            for key in stats:
                value = raw.get(key)
                if isinstance(value, int):
                    stats[key] = value
        payload = {
            "stub": False,
            "tool": "get_my_work_stats",
            "scope": scope_norm,
            "entity": entity_norm,
            "stats": stats,
            "next_steps": ["search_documents", "search_tasks", "get_my_queue_counts", "list_document_facets"],
        }
        audit_tool_call(tool="get_my_work_stats", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_my_work_stats", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
