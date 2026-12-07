# mcp_servers/edms/edms_adapter/tools/directories/list_directories.py

"""Tool: list_directories — local registry, no SED I/O."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.directories.registry import list_specs
from mcp_servers.edms.edms_adapter.directories.types import DirectoryCategory
from palatium_ai.domain.mcp.external_schemas import EDMS_DIRECTORY_CATEGORY_MAX_CHARS


async def list_directories(category: str = "") -> dict[str, Any]:
    """List SED directory catalogs for LLM routing (when/why/do-not-use)."""
    raw = (category or "").strip()[:EDMS_DIRECTORY_CATEGORY_MAX_CHARS]
    params: dict[str, object] = {"category": raw}
    audit_tool_call(tool="list_directories", principal="mcp", params=params, outcome="start")

    if raw:
        try:
            DirectoryCategory(raw.lower())
        except ValueError:
            payload = {
                "stub": True,
                "tool": "list_directories",
                "error": True,
                "code": "unknown_category",
                "message": f"Unknown category {raw!r}",
                "hint": "Use informational|org|appeals|contracts|aismv|archive|setup or empty",
                "allowed": [c.value for c in DirectoryCategory],
                "directories": [],
                "next_steps": ["list_directories"],
            }
            audit_tool_call(tool="list_directories", principal="user", params=params, outcome="unknown_category")
            return payload

    specs = list_specs(category=raw.lower() if raw else None)
    payload = {
        "stub": False,
        "tool": "list_directories",
        "category": raw or None,
        "directories": [spec.as_list_row() for spec in specs],
        "returned": len(specs),
        "next_steps": ["search_directory"],
    }
    audit_tool_call(tool="list_directories", principal="user", params=params, outcome="ok")
    return payload
