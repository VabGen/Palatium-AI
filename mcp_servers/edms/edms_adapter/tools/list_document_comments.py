# mcp_servers/edms/edms_adapter/tools/list_document_comments.py

"""Tool: list_document_comments — GET api/document-comment/{documentId}."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.normalize import normalize_comment_hits
from mcp_servers.edms.edms_adapter.tools._document_collection import run_document_collection_tool


async def list_document_comments(document_id: str) -> dict[str, Any]:
    """List document comments (whitelist; read-only)."""
    return await run_document_collection_tool(
        tool="list_document_comments",
        document_id=document_id,
        normalize=normalize_comment_hits,
        fetch=lambda client, token, doc_id: client.list_comments(bearer_token=token, document_id=doc_id),
        stub_hits=[
            {
                "comment_id": "1",
                "text": "Stub comment",
                "employee_id": "emp-1",
                "display_name": "Stub Commenter",
            }
        ],
        next_steps=["get_document", "get_employee"],
        hydrate_hint="employee_id → get_employee when author details needed.",
    )
