# src/palatium_ai/presentation/middleware/auth.py

"""Bearer JWT authentication middleware for /api/*."""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse

from palatium_ai.core.logging.context import org_id_var, user_id_var
from palatium_ai.core.security.inbound_bearer import reset_inbound_bearer, set_inbound_bearer
from palatium_ai.core.security.sed_bearer_context import reset_sed_bearer, set_sed_bearer
from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore
from palatium_ai.presentation.security.jwt import JwtTokenService, JwtValidationError
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.types import ASGIApp

    from palatium_ai.core.config.security import SecurityConfig

_PUBLIC_EXACT = frozenset(
    {
        "/health",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/",
    }
)
_PUBLIC_PREFIXES = ("/ui", "/docs/", "/redoc/")
_PUBLIC_API_POST = frozenset({"/api/auth/dev-token", "/api/auth/edms-exchange"})
_PUBLIC_API_GET = frozenset({"/api/auth/dev-hitl-step-up"})

#: OAuth callback is a *browser navigation*, not an API call: the provider redirects the
#: user with ``?code&state`` and no Authorization header. The router scopes the write by
#: the one-time ``state`` plus the HttpOnly cookie bound at ``/connect``, so an anonymous
#: GET cannot reach another user's tokens. The pattern names the two providers and the
#: five connector ids explicitly — no wildcard, so a stray ``/api/connectors/…`` route
#: stays authenticated by default (fail-closed).
_PUBLIC_OAUTH_CALLBACK = re.compile(r"^/api/connectors/(?:google|microsoft|gmail|calendar|drive|outlook|email)/callback$")


class AuthMiddleware(BaseHTTPMiddleware):
    """Attach `request.state.principal` after verifying Authorization bearer JWT."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        security: SecurityConfig,
        token_service: JwtTokenService,
        metrics_public: bool = True,
    ) -> None:
        super().__init__(app)
        self._security = security
        self._tokens = token_service
        self._metrics_public = metrics_public

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Verify bearer JWT for /api/* and attach principal to request.state."""
        if _is_public(request.url.path, request.method, metrics_public=self._metrics_public):
            return await call_next(request)

        if request.url.path == "/metrics":
            return await self._dispatch_authenticated(request, call_next)

        if not request.url.path.startswith("/api/"):
            return await call_next(request)

        return await self._dispatch_authenticated(request, call_next)

    async def _dispatch_authenticated(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        if not self._security.auth_enabled:
            request.state.principal = AuthPrincipal(subject="anonymous", roles=frozenset())
            user_token = user_id_var.set("anonymous")
            org_token = org_id_var.set(None)
            try:
                return await call_next(request)
            finally:
                user_id_var.reset(user_token)
                org_id_var.reset(org_token)

        header = request.headers.get("Authorization")
        if header is None or not header.lower().startswith("bearer "):
            return _unauthorized("Missing bearer token")
        token = header[7:].strip()
        if not token:
            return _unauthorized("Empty bearer token")

        try:
            principal = self._tokens.verify_bearer(token)
        except JwtValidationError as exc:
            return _unauthorized(str(exc))

        request.state.principal = principal
        user_token = user_id_var.set(principal.subject)
        org_token = org_id_var.set(principal.org_id)
        # Palatium inbound JWT (audit / legacy inbound source) — never logged.
        bearer_token = set_inbound_bearer(token)
        sed_raw = await _resolve_sed_bearer(request, principal)
        sed_token = set_sed_bearer(sed_raw)
        try:
            return await call_next(request)
        finally:
            user_id_var.reset(user_token)
            org_id_var.reset(org_token)
            reset_inbound_bearer(bearer_token)
            reset_sed_bearer(sed_token)


def _is_public(path: str, method: str, *, metrics_public: bool) -> bool:
    if path == "/metrics":
        return metrics_public
    if path in _PUBLIC_EXACT:
        return True
    if any(path.startswith(prefix) for prefix in _PUBLIC_PREFIXES):
        return True
    method_u = method.upper()
    if path in _PUBLIC_API_POST and method_u == "POST":
        return True
    if method_u == "GET" and _PUBLIC_OAUTH_CALLBACK.match(path) is not None:
        return True
    return path in _PUBLIC_API_GET and method_u == "GET"


async def _resolve_sed_bearer(request: Request, principal: AuthPrincipal) -> str | None:
    """Resolve Канцлер SED bearer for MCP forward (ADR 0031). Never invent a login."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return None
    source = settings.mcp.resolve_sed_bearer_source()
    if source == "smoke":
        secret = settings.mcp.edms_user_bearer
        if secret is None:
            return None
        text = secret.get_secret_value().strip()
        return text or None
    if source == "inbound":
        return None  # caller already bound inbound; MCP reads inbound_bearer
    # store: exact (sub, jti) — no fallback to another session of the same sub (I2a).
    jti = principal.token_id
    if not isinstance(jti, str) or not jti.strip():
        return None
    resources = getattr(request.app.state, "resources", None)
    raw_store = getattr(resources, "sed_bearer_store", None) if resources else None
    if not isinstance(raw_store, SedBearerStore):
        return None
    return await raw_store.get(subject=principal.subject, jti=jti.strip())


def _unauthorized(detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )
