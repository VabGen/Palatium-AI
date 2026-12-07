# mcp_servers/edms/edms_adapter/tools/list_document_recipients.py

"""Tool: list_document_recipients — GET api/document/{id}/recipient."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.normalize import normalize_recipient_hits
from mcp_servers.edms.edms_adapter.tools._document_collection import run_document_collection_tool


async def list_document_recipients(document_id: str) -> dict[str, Any]:
    """List document recipients (whitelist)."""
    return await run_document_collection_tool(
        tool="list_document_recipients",
        document_id=document_id,
        normalize=normalize_recipient_hits,
        fetch=lambda client, token, doc_id: client.list_recipients(bearer_token=token, document_id=doc_id),
        stub_hits=[
            {
                "recipient_id": "stub-recip-1",
                "name": "Stub recipient",
                "status": "NEW",
                "correspondent": {"id": "corr-1", "name": "Stub corr"},
            }
        ],
        next_steps=["get_document", "list_related_documents"],
    )
