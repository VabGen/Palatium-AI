# src/palatium_ai/presentation/middleware/edms_exchange_origin.py

"""Exact Origin allow-list for ``POST /api/auth/edms-exchange`` (ADR 0031 / I1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.types import ASGIApp

_EXCHANGE_PATH = "/api/auth/edms-exchange"


class EdmsExchangeOriginMiddleware(BaseHTTPMiddleware):
    """Refuse exchange when ``Origin`` is missing or not in the configured allow-list.

    Runs before exchange rate-limit so a rejected Origin does not consume budget.
    Empty allow-list is fail-closed (403 for every exchange) — never ``*`` / open.
    Settings still refuse empty Origins in staging/production at process start;
    development may boot with an empty list, but exchange stays closed until configured.
    """

    def __init__(self, app: ASGIApp, *, allowed_origins: tuple[str, ...]) -> None:
        super().__init__(app)
        self._allowed = frozenset(allowed_origins)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method.upper() != "POST" or request.url.path != _EXCHANGE_PATH:
            return await call_next(request)
        origin = (request.headers.get("origin") or "").strip()
        if not self._allowed or not origin or origin not in self._allowed:
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        return await call_next(request)
