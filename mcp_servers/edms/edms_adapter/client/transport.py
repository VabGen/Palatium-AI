# mcp_servers/edms/edms_adapter/client/transport.py

"""Async httpx transport for Канцлер NEXT."""

from __future__ import annotations

import time

from collections.abc import Mapping
from typing import Any

import httpx

from mcp_servers.edms.edms_adapter.auth import authorization_headers
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.sed_circuit import SED_UPSTREAM_CIRCUIT, SedUpstreamCircuit


class EdmsTransport:
    """Single HTTP entry to SED. Caller supplies user Bearer (092 / W4)."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        client: httpx.AsyncClient | None = None,
        circuit: SedUpstreamCircuit | None = None,
        tls_verify: bool = True,
    ) -> None:
        if not base_url.strip():
            raise EdmsClientError(
                code="config_missing_base_url",
                message="EDMS_BASE_URL is required for live mode",
                hint="Set EDMS_BASE_URL to the Канцлер API origin, or leave empty for stub mode",
            )
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._owned = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout_seconds,
            verify=tls_verify,
        )
        self._circuit = circuit if circuit is not None else SED_UPSTREAM_CIRCUIT

    async def aclose(self) -> None:
        """Close owned client."""
        if self._owned:
            await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        bearer_token: str,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
    ) -> httpx.Response:
        """Perform one SED request with user Bearer (circuit-guarded).

        ``files`` is httpx multipart: ``{field: (filename, content, content_type)}``.
        Mutually exclusive with ``json_body``.
        """
        if json_body is not None and files is not None:
            raise EdmsClientError(
                code="sed_request_invalid",
                message="Cannot send JSON body and multipart files together",
                hint="Use json_body for JSON APIs or files for attachment upload",
            )
        now = time.monotonic()
        if not self._circuit.allow_request(now):
            retry_after = max(0.0, self._circuit.open_until - now)
            raise EdmsClientError(
                code="sed_circuit_open",
                message="SED circuit is open after consecutive failures",
                hint=f"Retry after ~{retry_after:.0f}s; check Канцлер health",
            )
        headers = authorization_headers(bearer_token)
        try:
            response = await self._client.request(
                method,
                path,
                params=dict(params or {}),
                json=dict(json_body) if json_body is not None else None,
                files=dict(files) if files is not None else None,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            self._circuit.record_failure(time.monotonic())
            raise EdmsClientError(
                code="sed_timeout",
                message=f"SED timed out after {self._timeout}s",
                hint="Retry later or narrow the query",
            ) from exc
        except httpx.HTTPError as exc:
            self._circuit.record_failure(time.monotonic())
            raise EdmsClientError(
                code="sed_unreachable",
                message="SED HTTP transport failed",
                hint="Check EDMS_BASE_URL and network",
            ) from exc
        if response.status_code == 401:
            # Auth failures are actor/token issues — do not trip the shared circuit.
            raise EdmsClientError(
                code="sed_unauthorized",
                message="SED rejected the user token",
                hint="Refresh the user JWT and retry",
                status_code=401,
            )
        if response.status_code == 403:
            raise EdmsClientError(
                code="sed_forbidden",
                message="SED denied this operation for the user",
                hint="Check document/employee permissions in Канцлер",
                status_code=403,
            )
        if response.status_code == 404:
            raise EdmsClientError(
                code="sed_not_found",
                message="SED resource not found",
                hint="Verify the id from a prior search/get",
                status_code=404,
            )
        if response.status_code >= 500:
            self._circuit.record_failure(time.monotonic())
            raise EdmsClientError(
                code="sed_http_error",
                message=f"SED returned HTTP {response.status_code}",
                hint="Inspect SED logs; do not invent ids",
                status_code=response.status_code,
            )
        if response.status_code >= 400:
            # 4xx (other than auth/not-found handled above) — client error, no trip.
            raise EdmsClientError(
                code="sed_http_error",
                message=f"SED returned HTTP {response.status_code}",
                hint="Inspect SED logs; do not invent ids",
                status_code=response.status_code,
            )
        self._circuit.record_success()
        return response
