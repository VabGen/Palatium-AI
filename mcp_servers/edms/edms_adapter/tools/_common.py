# mcp_servers/edms/edms_adapter/tools/_common.py

"""Shared stub/live helpers for EDMS tools."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.auth import resolve_sed_bearer
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig, load_config


def config() -> EdmsAdapterConfig:
    """Load adapter config once per call (env may change in tests)."""
    return load_config()


def live_bearer() -> str | None:
    """Bearer for live SED calls (Host header / ContextVar / smoke env)."""
    return resolve_sed_bearer()


def require_live_token(cfg: EdmsAdapterConfig) -> str:
    """Fail-closed when live mode lacks a user bearer."""
    token = live_bearer()
    if cfg.live and not token:
        raise EdmsClientError(
            code="sed_token_missing",
            message="Live EDMS mode requires a SED user Bearer (Host X-EDMS-User-Bearer)",
            hint=(
                "Host must forward the inbound user JWT as X-EDMS-User-Bearer; "
                "for local smoke set EDMS_USER_BEARER, or clear EDMS_BASE_URL for stub mode"
            ),
        )
    if token is None:
        raise EdmsClientError(
            code="sed_token_missing",
            message="SED bearer missing",
            hint="Provide X-EDMS-User-Bearer or EDMS_USER_BEARER",
        )
    return token


def as_tool_error(exc: EdmsClientError) -> dict[str, Any]:
    """Map client error to tool payload."""
    return exc.as_dict()
