# mcp_servers/edms/edms_adapter/tools/list_document_additional_documents.py

"""Tool: list_document_additional_documents — GET …/additional-document."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.normalize import normalize_additional_document_hits
from mcp_servers.edms.edms_adapter.tools._document_collection import run_document_collection_tool


async def list_document_additional_documents(document_id: str) -> dict[str, Any]:
    """List additional documents attached to one RKK card."""
    return await run_document_collection_tool(
        tool="list_document_additional_documents",
        document_id=document_id,
        normalize=normalize_additional_document_hits,
        fetch=lambda client, token, doc_id: client.list_additional_documents(bearer_token=token, document_id=doc_id),
        stub_hits=[
            {
                "additional_document_id": "stub-add-1",
                "doc_number": "ADD-1",
                "type": {"id": "type-1", "name": "Stub add type"},
            }
        ],
        next_steps=["get_document", "list_document_attachments"],
    )
