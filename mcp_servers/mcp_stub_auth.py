# mcp_servers/mcp_stub_auth.py

"""Shared Bearer helpers for MCP stubs (opaque token + env flags).

Phase 3 stubs prefer ``MCP_JWT_SECRET`` / ``JWT_SECRET`` via ``mcp_stub_runtime``;
``MCP_AUTH_TOKEN`` remains a MultiAuth fallback for local/legacy.
"""

from __future__ import annotations

import os
import secrets

from fastapi import Header, HTTPException, status

# 020: anonymous MCP is a local-bootstrap escape hatch; never valid on a hardened perimeter.
_HARDENED_ENVIRONMENTS = frozenset({"staging", "stage", "production", "prod"})
#: The *only* values that may open an anonymous perimeter. Anything else — including an
#: unknown or misspelled value such as ``prodction`` — is treated as hardened, because the
#: old rule (``not in {staging, production}``) let a typo switch the guard off. Fail closed.
_LOCAL_ENVIRONMENTS = frozenset({"development", "dev", "local", "test", "testing"})


def configured_mcp_token() -> str | None:
    """Return MCP_AUTH_TOKEN when set (empty string → None)."""
    raw = os.environ.get("MCP_AUTH_TOKEN", "").strip()
    return raw or None


def _runtime_environment() -> str:
    """Best-effort deployment environment for the standalone MCP stub processes."""
    for key in ("ENVIRONMENT", "PALATIUM_ENVIRONMENT", "APP_ENVIRONMENT"):
        value = os.environ.get(key, "").strip().lower()
        if value:
            return value
    return "development"


def anon_mcp_allowed() -> bool:
    """Explicit local-only opt-in when MCP_AUTH_TOKEN is unset (default: deny).

    Ignored in staging/production: the flag can never open an anonymous MCP perimeter there.
    A *misspelled* environment is ignored too: only an explicit local/deployment value may
    allow anonymous access, so ``ENVIRONMENT=prodction`` denies instead of failing open.
    """
    raw = os.environ.get("MCP_ALLOW_ANON", "").strip().lower()
    if raw not in {"1", "true", "yes"}:
        return False
    env = _runtime_environment()
    if env in _HARDENED_ENVIRONMENTS:
        return False
    return env in _LOCAL_ENVIRONMENTS


def require_mcp_bearer(authorization: str | None = Header(default=None)) -> None:
    """Require a matching Bearer token for stub JSON-RPC.

    Fail-closed: missing MCP_AUTH_TOKEN rejects all callers unless MCP_ALLOW_ANON
    is explicitly set (local bootstrap only). Empty Bearer / whitespace-only
    tokens are always rejected when a token is configured.
    """
    expected = configured_mcp_token()
    if expected is None:
        if anon_mcp_allowed():
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MCP_AUTH_TOKEN required (set MCP_ALLOW_ANON=1 only for local bootstrap)",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
