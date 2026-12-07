# mcp_servers/edms/edms_adapter/auth.py

"""SED user Bearer resolution (not the MCP ``aud=mcp:edms`` Host JWT).

Resolution order (fail-closed for live SED):
1. Explicit ContextVar bind (tests / request middleware)
2. HTTP headers ``X-EDMS-User-Bearer`` (+ optional ``X-EDMS-Actor-User-Id``)
3. Smoke-only env ``EDMS_USER_BEARER`` (never a service account)
"""

from __future__ import annotations

import os

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

SED_USER_BEARER_HEADER = "x-edms-user-bearer"
SED_ACTOR_USER_ID_HEADER = "x-edms-actor-user-id"

_sed_bearer: ContextVar[str | None] = ContextVar("edms_sed_bearer", default=None)
_sed_actor: ContextVar[str | None] = ContextVar("edms_sed_actor", default=None)


def authorization_headers(bearer_token: str) -> dict[str, str]:
    """Build Канцлер ``Authorization`` header from a raw or Bearer token."""
    token = bearer_token.strip()
    if not token:
        raise ValueError("SED bearer token is required for live EDMS calls")
    if token.lower().startswith("bearer "):
        return {"Authorization": token}
    return {"Authorization": f"Bearer {token}"}


def optional_smoke_bearer() -> str | None:
    """Optional ``EDMS_USER_BEARER`` for local live smoke (never a service account)."""
    raw = os.environ.get("EDMS_USER_BEARER", "").strip()
    return raw or None


def bind_sed_auth(
    *,
    bearer: str | None = None,
    actor_user_id: str | None = None,
) -> tuple[Token[str | None], Token[str | None]]:
    """Bind per-request SED bearer + actor (tests / Host header mirror)."""
    cleaned_bearer = bearer.strip() if isinstance(bearer, str) else None
    cleaned_actor = actor_user_id.strip() if isinstance(actor_user_id, str) else None
    return (
        _sed_bearer.set(cleaned_bearer or None),
        _sed_actor.set(cleaned_actor or None),
    )


def reset_sed_auth(
    tokens: tuple[Token[str | None], Token[str | None]],
) -> None:
    """Restore prior SED auth ContextVars."""
    bearer_token, actor_token = tokens
    _sed_bearer.reset(bearer_token)
    _sed_actor.reset(actor_token)


@contextmanager
def override_sed_auth(
    *,
    bearer: str | None = None,
    actor_user_id: str | None = None,
) -> Iterator[None]:
    """Temporarily bind SED auth for unit tests."""
    handles = bind_sed_auth(bearer=bearer, actor_user_id=actor_user_id)
    try:
        yield
    finally:
        reset_sed_auth(handles)


def _headers_snapshot() -> dict[str, str]:
    """Best-effort FastMCP HTTP headers (empty outside a request)."""
    try:
        from fastmcp.server.dependencies import get_http_headers
    except ImportError:  # pragma: no cover - FastMCP always present in adapter runtime
        return {}
    return get_http_headers()


def resolve_sed_bearer() -> str | None:
    """Resolve SED user Bearer without inventing a service login."""
    bound = _sed_bearer.get()
    if bound:
        return bound
    headers = _headers_snapshot()
    header_tok = headers.get(SED_USER_BEARER_HEADER, "").strip()
    if header_tok:
        if header_tok.lower().startswith("bearer "):
            return header_tok[7:].strip() or None
        return header_tok
    return optional_smoke_bearer()


def resolve_sed_actor_user_id() -> str | None:
    """Resolve actor user id for tenancy/idempotency fencing (not ACL)."""
    bound = _sed_actor.get()
    if bound:
        return bound
    headers = _headers_snapshot()
    header_actor = headers.get(SED_ACTOR_USER_ID_HEADER, "").strip()
    return header_actor or None
