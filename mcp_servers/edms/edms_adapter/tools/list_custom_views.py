# mcp_servers/edms/edms_adapter/tools/list_custom_views.py

"""Tool: list_custom_views — GET api/custom-view (ids for search_documents.custom_view_id)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.custom_views import CustomViewsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_MAX = 50


async def list_custom_views() -> dict[str, Any]:
    """List current-user SED custom views (id+name only)."""
    cfg = config()
    params: dict[str, object] = {}
    audit_tool_call(tool="list_custom_views", principal="mcp", params=params, outcome="start")

    if not cfg.live:
        views = [{"id": "stub-view-1", "name": "Stub custom view"}]
        payload = {
            "stub": True,
            "tool": "list_custom_views",
            "views": views,
            "returned": len(views),
            "truncated": False,
            "next_steps": ["search_documents"],
            "hydrate_hint": "Pass views[].id as search_documents.custom_view_id.",
        }
        audit_tool_call(tool="list_custom_views", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await CustomViewsClient(transport).list_mine(bearer_token=token)
        items = raw if isinstance(raw, list) else []
        views: list[dict[str, str]] = []
        for item in items[:_MAX]:
            if not isinstance(item, dict):
                continue
            vid = item.get("id")
            if vid is None:
                continue
            views.append(
                {
                    "id": str(vid),
                    "name": truncate_text(item.get("name") or "", max_chars=cfg.title_max_chars),
                }
            )
        payload = {
            "stub": False,
            "tool": "list_custom_views",
            "views": views,
            "returned": len(views),
            "truncated": len(items) > len(views),
            "next_steps": ["search_documents"],
        }
        if views:
            payload["hydrate_hint"] = "Pass views[].id as search_documents.custom_view_id."
        audit_tool_call(tool="list_custom_views", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_custom_views", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
