# mcp_servers/edms/edms_adapter/tools/list_saved_search_filters.py

"""Tool: list_saved_search_filters — GET api/filter/employee|all."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.client.saved_filters import SavedFiltersClient
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_MAX = 50


async def list_saved_search_filters(scope: str = "employee") -> dict[str, Any]:
    """List saved SED search templates (ids for search_documents.saved_filter_id)."""
    cfg = config()
    scope_norm = (scope or "employee").strip().lower()
    params: dict[str, object] = {"scope": scope_norm}
    audit_tool_call(tool="list_saved_search_filters", principal="mcp", params=params, outcome="start")
    if scope_norm not in {"employee", "all"}:
        return as_tool_error(
            EdmsClientError(
                code="invalid_scope",
                message="scope must be employee or all",
                hint="Default scope=employee (mine)",
            )
        )

    if not cfg.live:
        filters = [{"id": "stub-filter-1", "name": "Stub saved search", "color": "#000000"}]
        payload = {
            "stub": True,
            "tool": "list_saved_search_filters",
            "scope": scope_norm,
            "filters": filters,
            "returned": len(filters),
            "truncated": False,
            "next_steps": ["get_saved_search_filter", "search_documents"],
        }
        audit_tool_call(tool="list_saved_search_filters", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        client = SavedFiltersClient(transport)
        raw = (
            await client.list_mine(bearer_token=token) if scope_norm == "employee" else await client.list_all(bearer_token=token)
        )
        items = raw if isinstance(raw, list) else []
        filters: list[dict[str, str]] = []
        for item in items[:_MAX]:
            if not isinstance(item, dict):
                continue
            fid = item.get("id")
            if fid is None:
                continue
            filters.append(
                {
                    "id": str(fid),
                    "name": truncate_text(item.get("name") or "", max_chars=cfg.title_max_chars),
                    "color": truncate_text(item.get("color") or "", max_chars=32),
                }
            )
        payload = {
            "stub": False,
            "tool": "list_saved_search_filters",
            "scope": scope_norm,
            "filters": filters,
            "returned": len(filters),
            "truncated": len(items) > len(filters),
            "next_steps": ["get_saved_search_filter", "search_documents"],
        }
        audit_tool_call(tool="list_saved_search_filters", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(
            tool="list_saved_search_filters",
            principal="user",
            params=params,
            outcome=exc.code,
        )
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
