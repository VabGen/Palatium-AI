# mcp_servers/edms/edms_adapter/client/correspondents.py

"""Correspondent create (CorrespondentController) — write path."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import assert_write_http_ok


class CorrespondentsClient:
    """Thin correspondent write API surface."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def create(
        self,
        *,
        bearer_token: str,
        name: str,
        code: str,
        address: str = "",
        mail: str = "",
        phone: str = "",
    ) -> dict[str, Any]:
        """``POST api/correspondent/v2`` — CREATE_CORRESPONDENT; type forced NORMAL by SED."""
        nm = name.strip()
        cd = code.strip()
        if not nm:
            raise EdmsClientError(
                code="correspondent_name_required",
                message="name is required to create a correspondent",
                hint="Pass the organization/person name from the letter or file",
            )
        if not cd:
            raise EdmsClientError(
                code="correspondent_code_required",
                message="code is required (SED Post validation)",
                hint="Pass a short unique code; often derived from the name for HITL review",
            )
        correspondent: dict[str, Any] = {
            "name": nm,
            "code": cd,
            "type": "NORMAL",
            "active": True,
        }
        addr = address.strip()
        if addr:
            correspondent["address"] = addr
        email = mail.strip()
        if email:
            correspondent["mail"] = email
        ph = phone.strip()
        if ph:
            correspondent["phone"] = ph
        response = await self._transport.request(
            "POST",
            "/api/correspondent/v2",
            bearer_token=bearer_token,
            json_body={"correspondent": correspondent},
        )
        assert_write_http_ok(response.status_code)
        raw = response.json()
        if not isinstance(raw, dict):
            raise EdmsClientError(
                code="sed_write_bad_body",
                message="SED create correspondent returned a non-object body",
                hint="Inspect SED logs; do not invent correspondent_id",
                status_code=response.status_code,
            )
        return raw
