# mcp_servers/edms/edms_adapter/client/saved_filters.py

"""Saved search templates (FilterController) — read only."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport


class SavedFiltersClient:
    """Thin saved-filter API surface."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def list_mine(self, *, bearer_token: str) -> Any:
        """``GET api/filter/employee``."""
        response = await self._transport.request(
            "GET",
            "/api/filter/employee",
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_all(self, *, bearer_token: str) -> Any:
        """``GET api/filter``."""
        response = await self._transport.request(
            "GET",
            "/api/filter",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_by_id(self, *, bearer_token: str, filter_id: str) -> Any:
        """``GET api/filter/id/{id}``."""
        fid = filter_id.strip()
        if not fid or "*" in fid or "?" in fid:
            raise EdmsClientError(
                code="invalid_saved_filter_id",
                message="saved_filter_id must be an exact id",
                hint="Take id from list_saved_search_filters",
            )
        response = await self._transport.request(
            "GET",
            f"/api/filter/id/{fid}",
            bearer_token=bearer_token,
        )
        return response.json()


def saved_filter_field_map(raw: Any) -> dict[str, Any]:
    """Extract FilterDto.field map for DocumentFilter merge."""
    if not isinstance(raw, dict):
        return {}
    field = raw.get("field")
    if isinstance(field, dict):
        return dict(field)
    return {}
