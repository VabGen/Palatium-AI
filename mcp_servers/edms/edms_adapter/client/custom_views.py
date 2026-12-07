# mcp_servers/edms/edms_adapter/client/custom_views.py

"""Custom document views (CustomViewController) — read only."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport


class CustomViewsClient:
    """Thin custom-view API surface."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def list_mine(self, *, bearer_token: str) -> Any:
        """``GET api/custom-view`` — views for the current SED user."""
        response = await self._transport.request(
            "GET",
            "/api/custom-view",
            bearer_token=bearer_token,
        )
        return response.json()
