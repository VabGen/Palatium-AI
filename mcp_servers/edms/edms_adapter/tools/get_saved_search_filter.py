# mcp_servers/edms/edms_adapter/tools/get_saved_search_filter.py

"""Tool: get_saved_search_filter — GET api/filter/id/{id}."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import summarize_saved_filter
from mcp_servers.edms.edms_adapter.client.saved_filters import SavedFiltersClient
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_FILTER_ID_MAX_CHARS


async def get_saved_search_filter(saved_filter_id: str) -> dict[str, Any]:
    """Fetch one saved search template (field keys + preview) by exact id."""
    cfg = config()
    fid = saved_filter_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    params: dict[str, object] = {"saved_filter_id": fid}
    audit_tool_call(tool="get_saved_search_filter", principal="mcp", params=params, outcome="start")
    if not fid:
        raise ValueError("saved_filter_id is required")
    if "*" in fid or "?" in fid:
        raise ValueError("saved_filter_id must be exact (no wildcards)")

    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_saved_search_filter",
            "filter": {
                "filter_id": fid,
                "name": f"Stub filter {fid}",
                "color": "#000000",
                "field_keys": ["shortSummary", "docCategories"],
                "field_preview": {"shortSummary": "stub"},
            },
            "next_steps": ["search_documents", "list_saved_search_filters"],
        }
        audit_tool_call(tool="get_saved_search_filter", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await SavedFiltersClient(transport).get_by_id(bearer_token=token, filter_id=fid)
        payload = {
            "stub": False,
            "tool": "get_saved_search_filter",
            "filter": summarize_saved_filter(raw, filter_id=fid, title_max_chars=cfg.title_max_chars),
            "next_steps": ["search_documents", "list_saved_search_filters"],
        }
        audit_tool_call(tool="get_saved_search_filter", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_saved_search_filter", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
