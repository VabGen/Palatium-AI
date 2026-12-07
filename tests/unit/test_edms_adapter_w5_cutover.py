# tests/unit/test_edms_adapter_w5_cutover.py

"""W5: entrypoint≡adapter, pin/schema/gateway parity, upstream header forward."""

from __future__ import annotations

import importlib
import sys

from pathlib import Path

import pytest

from mcp_servers.gateway.pin_allowlist import GATEWAY_PINNED_TOOLS, allowlist_for
from palatium_ai.domain.mcp.tool_policy import pinned_tool_names


@pytest.fixture(autouse=True)
def _restore_mcp_servers_modules() -> object:
    """``sys.modules.pop`` here is deliberate (re-import with fresh env) but NOT scoped.

    ``monkeypatch`` does not track ``sys.modules``, so without this fixture the popped
    modules stay gone for the rest of the session and later EDMS tests re-import a
    half-initialised package (order-dependent failures). Snapshot and restore instead.
    """
    prefix = "mcp_servers"
    saved = {name: module for name, module in sys.modules.items() if name == prefix or name.startswith(f"{prefix}.")}
    try:
        yield
    finally:
        for name in [n for n in sys.modules if n == prefix or n.startswith(f"{prefix}.")]:
            if name not in saved:
                sys.modules.pop(name, None)
        sys.modules.update(saved)


def _load_edms_entrypoint(monkeypatch: pytest.MonkeyPatch) -> object:
    """Import public entrypoint with fail-closed stub auth env (same as wave7)."""
    for mod in tuple(sys.modules):
        if (
            mod == "mcp_servers.edms.edms_mcp_server"
            or mod == "mcp_servers.edms.edms_adapter.server"
            or mod == "mcp_servers"
            or mod.startswith("mcp_servers.")
        ):
            sys.modules.pop(mod, None)
    monkeypatch.setenv("MCP_AUTH_TOKEN", "w5-cutover-token")
    monkeypatch.delenv("MCP_JWT_SECRET", raising=False)
    monkeypatch.delenv("MCP_ALLOW_ANON", raising=False)
    return importlib.import_module("mcp_servers.edms.edms_mcp_server")


@pytest.mark.asyncio()
async def test_entrypoint_reexports_adapter_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _load_edms_entrypoint(monkeypatch)
    adapter = importlib.import_module("mcp_servers.edms.edms_adapter.server")
    assert entry.mcp is adapter.mcp
    assert entry.app is adapter.app


@pytest.mark.asyncio()
async def test_registered_tools_match_host_pins_and_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _load_edms_entrypoint(monkeypatch)
    tools = await entry.mcp.list_tools()  # type: ignore[attr-defined]
    names = frozenset(tool.name for tool in tools)
    assert names == pinned_tool_names("edms")
    assert names == allowlist_for("edms")
    assert names == GATEWAY_PINNED_TOOLS["edms"]
    assert "platform" not in GATEWAY_PINNED_TOOLS


def test_compose_mcp_module_stays_public_entrypoint() -> None:
    """Compose must keep the stable module path (not edms_adapter.server)."""
    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    text = compose.read_text(encoding="utf-8")
    assert "MCP_MODULE: mcp_servers.edms.edms_mcp_server" in text
    assert "EDMS_BASE_URL: ${EDMS_BASE_URL:-}" in text
    assert "EDMS_USER_BEARER: ${EDMS_USER_BEARER:-}" in text


def test_gateway_upstream_client_forwards_incoming_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_AUTH_TOKEN", "w5-gateway-token")
    monkeypatch.delenv("MCP_ALLOW_ANON", raising=False)
    monkeypatch.delenv("MCP_JWT_SECRET", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("MCP_UPSTREAM_BEARER", raising=False)
    for mod in (
        "mcp_servers.gateway.gateway_mcp_server",
        "mcp_servers.gateway.pin_allowlist",
    ):
        sys.modules.pop(mod, None)

    captured: list[dict[str, object]] = []

    class _CaptureProxyClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            captured.append(dict(kwargs))
            self.args = args

    monkeypatch.setattr(
        "mcp_servers.gateway.gateway_mcp_server.ProxyClient",
        _CaptureProxyClient,
    )
    from mcp_servers.gateway import gateway_mcp_server as gateway_mod

    gateway_mod._upstream_client("http://127.0.0.1:8080")
    monkeypatch.setenv("MCP_UPSTREAM_BEARER", "upstream-static")
    gateway_mod._upstream_client("http://127.0.0.1:8080")

    assert len(captured) == 2
    assert captured[0]["forward_incoming_headers"] is True
    assert captured[1]["forward_incoming_headers"] is True
    assert captured[1]["auth"] == "upstream-static"
