# mcp_servers/edms/edms_adapter/tools/get_directory_item.py

"""Tool: get_directory_item — GET {directory path}/{item_id}."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.directories import DirectoriesClient, detail_base_path
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import summarize_directory_item
from mcp_servers.edms.edms_adapter.directories.registry import allowed_directory_ids, by_id
from mcp_servers.edms.edms_adapter.directories.types import DirectoryId
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_DIRECTORY_ID_MAX_CHARS,
    EDMS_FILTER_ID_MAX_CHARS,
    EDMS_FILTER_LIST_MAX_CHARS,
)


async def get_directory_item(
    directory_id: str,
    item_id: str,
    includes: str = "",
) -> dict[str, Any]:
    """Fetch one SED directory entry by catalog id + item id."""
    cfg = config()
    dir_id = directory_id.strip()[:EDMS_DIRECTORY_ID_MAX_CHARS]
    iid = item_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    inc = includes.strip()[:EDMS_FILTER_LIST_MAX_CHARS]
    params: dict[str, object] = {"directory_id": dir_id, "item_id": iid, "includes": inc}
    audit_tool_call(tool="get_directory_item", principal="mcp", params=params, outcome="start")
    if not dir_id or not iid:
        raise ValueError("directory_id and item_id are required")

    spec = by_id(dir_id)
    if spec is None:
        payload = {
            "stub": not cfg.live,
            "tool": "get_directory_item",
            "error": True,
            "code": "unknown_directory",
            "message": f"Unknown directory_id {dir_id!r}",
            "hint": "Call list_directories and use an id from the catalog",
            "allowed": list(allowed_directory_ids()),
            "next_steps": ["list_directories"],
        }
        audit_tool_call(tool="get_directory_item", principal="user", params=params, outcome="unknown_directory")
        return payload

    if spec.id in {DirectoryId.EMPLOYEES, DirectoryId.EMPLOYEES_FIRED}:
        return as_tool_error(
            EdmsClientError(
                code="use_get_employee",
                message="Employee catalog items hydrate via get_employee(employee_id)",
                hint="Pass the hit id to get_employee",
            )
        )

    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_directory_item",
            "directory_id": spec.id.value,
            "item_id": iid,
            "path": f"{detail_base_path(spec)}/{iid}",
            "item": {"id": iid, "name": f"Stub {spec.id.value} {iid}"},
            "next_steps": ["search_directory", "search_documents", "get_document"],
        }
        audit_tool_call(tool="get_directory_item", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DirectoriesClient(transport).get_by_id(
            spec,
            bearer_token=token,
            item_id=iid,
            includes=inc,
        )
        payload = {
            "stub": False,
            "tool": "get_directory_item",
            "directory_id": spec.id.value,
            "item_id": iid,
            "path": f"{detail_base_path(spec)}/{iid}",
            "item": summarize_directory_item(raw, item_id=iid, title_max_chars=cfg.title_max_chars),
            "next_steps": ["search_directory", "search_documents", "get_document"],
        }
        audit_tool_call(tool="get_directory_item", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_directory_item", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
