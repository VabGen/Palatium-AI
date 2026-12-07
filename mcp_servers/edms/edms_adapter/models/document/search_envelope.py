# mcp_servers/edms/edms_adapter/models/document/search_envelope.py

"""MCP tool search envelope (Host/EVAL contract) — not a JavaEdms DTO."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.models.common.base import WireDto
from mcp_servers.edms.edms_adapter.models.document.hit import DocumentHit


class SearchEnvelope(WireDto):
    """Adapter output shape: ``hits`` / ``total`` / ``returned`` / ``truncated``.

    SoT: TOOL_CATALOG / EVAL_SET (not SliceDto). Built by normalize layer later.
    """

    hits: list[DocumentHit]
    total: int
    returned: int
    truncated: bool
