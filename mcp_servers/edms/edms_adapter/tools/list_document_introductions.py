# mcp_servers/edms/edms_adapter/tools/list_document_introductions.py

"""Tool: list_document_introductions — GET api/document/{id}/introduction."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.normalize import normalize_introduction_hits
from mcp_servers.edms.edms_adapter.tools._document_collection import run_document_collection_tool


async def list_document_introductions(document_id: str) -> dict[str, Any]:
    """List introduction/ознакомление rows for one document."""
    return await run_document_collection_tool(
        tool="list_document_introductions",
        document_id=document_id,
        normalize=normalize_introduction_hits,
        fetch=lambda client, token, doc_id: client.list_introductions(bearer_token=token, document_id=doc_id),
        stub_hits=[
            {
                "introduction_id": "stub-intro-1",
                "author": {"employee_id": "emp-1", "display_name": "Stub Author"},
                "comment": "Stub introduction",
            }
        ],
        next_steps=["get_document", "get_employee"],
        hydrate_hint="Author employee_id → get_employee when details needed.",
    )
