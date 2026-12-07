# mcp_servers/gateway/gateway_mcp_server.py

"""MCP gateway: ProxyProvider → upstream + pin allowlist (Phase 6).

Does **not** invent EDMS/analytics business APIs (090). Point
``MCP_UPSTREAM_URL`` at the EDMS/analytics MCP adapter (compose ``mcp-edms`` /
``mcp-analytics``) that already speaks MCP with Host-pinned tool names/schemas.

Inbound custom headers (``X-EDMS-User-Bearer``, ``X-EDMS-Actor-User-Id``) are
forwarded to upstream by default (``ProxyClient(forward_incoming_headers=True)``)
so live SED on-behalf-of survives the optional gateway hop (W4/W5).

Platform is never proxied — Host ``PlatformToolHandler`` only.

Env (uvicorn):
  MCP_GATEWAY_SERVER=edms|analytics
  MCP_UPSTREAM_URL=http://mcp-edms:8080
  MCP_UPSTREAM_HTTP_ALLOWED_HOSTS= optional comma-separated http:// upstream allowlist
  MCP_UPSTREAM_BEARER= optional Bearer for upstream (Host→gateway JWT / static)
  MCP_JWT_* / MCP_AUTH_TOKEN — same Host-facing auth as adapters (aud=mcp:<server>)
"""

from __future__ import annotations

import os

from collections.abc import Collection
from typing import Any

from fastmcp.server.providers.proxy import FastMCPProxy, ProxyClient

from mcp_servers.gateway.pin_allowlist import allowlist_for
from mcp_servers.gateway.pin_filter import PinAllowlistMiddleware
from mcp_servers.gateway.upstream_policy import assert_upstream_url_safe, env_http_allowed_hosts
from mcp_servers.mcp_stub_hardening import harden_asgi_app
from mcp_servers.mcp_stub_runtime import build_stub_auth, mount_health


def _upstream_client(upstream_url: str) -> ProxyClient[Any]:
    """Upstream MCP client; keep SED forward headers (W4) across the gateway hop."""
    bearer = os.environ.get("MCP_UPSTREAM_BEARER", "").strip()
    # Explicit True: X-EDMS-* must reach the adapter (default today, pin the contract).
    if bearer:
        return ProxyClient(upstream_url, auth=bearer, forward_incoming_headers=True)
    return ProxyClient(upstream_url, forward_incoming_headers=True)


def build_gateway(
    *,
    server_name: str,
    upstream_url: str,
    http_allowed_hosts: Collection[str] | None = None,
) -> FastMCPProxy:
    """Build Host-facing FastMCP proxy with pin-name filter + upstream SSRF gate."""
    if server_name not in {"edms", "analytics"}:
        raise ValueError(f"MCP gateway does not proxy {server_name!r} (platform is Host-local only; never proxied)")
    if not upstream_url.strip():
        raise ValueError("upstream_url is required")
    # Fail closed before any proxy is built (020): a proxied URL is attacker-reachable.
    assert_upstream_url_safe(upstream_url, http_allowed_hosts=http_allowed_hosts)
    allowed = allowlist_for(server_name)
    proxy = FastMCPProxy(
        client_factory=lambda: _upstream_client(upstream_url),
        name=server_name,
        instructions=(
            f"Palatium MCP gateway for {server_name}. "
            "Only platform-pinned tool names are exposed; "
            "Host ToolPolicy fingerprints remain the execution gate. "
            "Upstream is the thin EDMS/analytics adapter (ADR 0030)."
        ),
        auth=build_stub_auth(server_name=server_name),
        mask_error_details=True,
        provider_error_strategy="raise",
        identity="proxy",
    )
    proxy.add_middleware(PinAllowlistMiddleware(allowed))
    mount_health(proxy, server=f"gateway:{server_name}")
    return proxy


def build_app_from_env() -> object:
    """ASGI app for uvicorn — requires MCP_GATEWAY_SERVER + MCP_UPSTREAM_URL."""
    server = os.environ.get("MCP_GATEWAY_SERVER", "").strip()
    upstream = os.environ.get("MCP_UPSTREAM_URL", "").strip()
    if server not in {"edms", "analytics"}:
        raise RuntimeError("MCP_GATEWAY_SERVER must be 'edms' or 'analytics' (platform is Host-local only; never proxied)")
    if not upstream:
        raise RuntimeError("MCP_UPSTREAM_URL is required (point at mcp-edms / mcp-analytics adapter)")
    return harden_asgi_app(
        build_gateway(
            server_name=server,
            upstream_url=upstream,
            http_allowed_hosts=env_http_allowed_hosts(),
        ).http_app(path="/"),
    )


# Uvicorn target: ``gateway_mcp_server:app``
app = build_app_from_env() if os.environ.get("MCP_GATEWAY_SERVER", "").strip() else None
