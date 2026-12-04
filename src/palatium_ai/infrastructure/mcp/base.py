# src/palatium_ai/infrastructure/mcp/base.py

"""FastMCP HTTP client for MCP servers (Streamable HTTP, protocol auto-negotiate)."""

from __future__ import annotations

import asyncio

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, TypeVar

import httpx
import structlog

from jsonschema import Draft202012Validator
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_fixed,
)

from palatium_ai.domain.mcp.models import (
    JsonRpcError,
    MCPToolCall,
    MCPToolDescriptor,
    MCPToolResult,
    MCPToolSummary,
)
from palatium_ai.infrastructure.mcp.jwt_auth import resolve_settings_bearer

if TYPE_CHECKING:
    from palatium_ai.core.config.settings import Settings

T = TypeVar("T")

logger = structlog.get_logger(__name__)

# FastMCP Streamable HTTP sessions race when two Clients open the same URL
# concurrently (late JSON-RPC id, cancel, spurious -32000). One lock per URL.
_session_locks: dict[str, asyncio.Lock] = {}
_session_locks_guard = asyncio.Lock()


async def _session_lock_for(server_url: str) -> asyncio.Lock:
    """Return the per-URL lock that serializes FastMCP Client sessions."""
    async with _session_locks_guard:
        lock = _session_locks.get(server_url)
        if lock is None:
            lock = asyncio.Lock()
            _session_locks[server_url] = lock
        return lock


def _normalize_server_url(url: str) -> str:
    """FastMCP Client expects a trailing slash when MCP is mounted at ``/``."""
    stripped = url.strip()
    if not stripped:
        return stripped
    return stripped if stripped.endswith("/") else f"{stripped}/"


def _is_transient_mcp_error(exc: BaseException) -> bool:
    """Retry transport failures and upstream 5xx; never retry auth/client errors."""
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return False


def _tool_to_descriptor(tool: Any) -> MCPToolDescriptor:
    """Map FastMCP / MCP SDK tool object to platform MCPToolDescriptor.

    Strips server risk attestation (annotations / sideEffect / riskTier) — Host
    ToolPolicy pins are the only authority (Phase 5 control plane).
    """
    if hasattr(tool, "model_dump"):
        raw = tool.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(tool, dict):
        raw = dict(tool)
    else:
        raw = {
            "name": getattr(tool, "name", ""),
            "description": getattr(tool, "description", "") or "",
            "inputSchema": getattr(tool, "inputSchema", None)
            or getattr(tool, "input_schema", None)
            or getattr(tool, "parameters", {})
            or {},
        }
    # Client model_dump uses input_schema; AliasChoices accept both.
    if "inputSchema" not in raw and "input_schema" in raw:
        raw = {**raw, "inputSchema": raw["input_schema"]}
    if "parameters" in raw and not raw.get("inputSchema") and not raw.get("input_schema"):
        raw = {**raw, "inputSchema": raw["parameters"]}
    for untrusted in ("annotations", "side_effect", "sideEffect", "risk_tier", "riskTier"):
        raw.pop(untrusted, None)
    return MCPToolDescriptor.model_validate(raw)


def _content_to_dicts(content: Any) -> list[dict[str, object]]:
    """Normalize CallToolResult.content to JSON-serializable dict blocks."""
    if not content:
        return []
    out: list[dict[str, object]] = []
    for item in content:
        if hasattr(item, "model_dump"):
            dumped = item.model_dump(exclude_none=True)
            block: dict[str, object] = {
                "type": str(dumped.get("type", "text")),
                "text": str(dumped.get("text", "")),
            }
            out.append(block)
        elif isinstance(item, dict):
            out.append(dict(item))
        else:
            out.append({"type": "text", "text": str(item)})
    return out


class MCPJsonRpcClient:
    """Host→MCP client via ``fastmcp.Client`` (keeps historical class name for tests)."""

    def __init__(
        self,
        server_url: str,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        *,
        server_name: str | None = None,
    ) -> None:
        self._server_url = _normalize_server_url(server_url)
        self._settings = settings
        self._server_name = server_name
        self._http_client = http_client

    @property
    def http_client(self) -> httpx.AsyncClient:
        """Shared HTTP client used by registry health checks (not by FastMCP Client)."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.mcp.timeout_seconds),
            )
        return self._http_client

    def _auth_token(self) -> str | None:
        if self._server_name is not None:
            return resolve_settings_bearer(self._settings, self._server_name)
        mcp = self._settings.mcp
        if getattr(mcp, "auth_token", None) is not None:
            token = mcp.auth_token
            if token is None:
                return None
            return token.get_secret_value() if hasattr(token, "get_secret_value") else str(token)
        return None

    def _auth_headers(self) -> dict[str, str]:
        """Bearer headers for health probes (FastMCP Client uses ``auth=`` separately)."""
        token = self._auth_token()
        if not token:
            return {}
        return {"Authorization": f"Bearer {token}"}

    def _sed_forward_headers(self) -> dict[str, str]:
        """Forward SED user bearer + actor id to EDMS MCP (ADR 0031).

        Host→MCP ``Authorization`` remains ``aud=mcp:edms``; SED calls use
        ``X-EDMS-User-Bearer`` only. Never invent a SED login here.

        Source (``EDMS_SED_BEARER_SOURCE``):
        - ``store`` / ``smoke`` — request-scoped SED bearer from middleware
        - ``inbound`` — legacy Palatium inbound JWT (broken against Канцлер HS256)
        Actor id is always forwarded for write fencing.
        """
        if self._server_name != "edms":
            return {}
        from palatium_ai.core.logging.context import user_id_var
        from palatium_ai.core.security.inbound_bearer import current_inbound_bearer
        from palatium_ai.core.security.sed_bearer_context import current_sed_bearer

        headers: dict[str, str] = {}
        source = self._settings.mcp.resolve_sed_bearer_source()
        sed_bearer = current_inbound_bearer() if source == "inbound" else current_sed_bearer()
        if sed_bearer:
            headers["X-EDMS-User-Bearer"] = sed_bearer
        actor = user_id_var.get()
        if actor:
            headers["X-EDMS-Actor-User-Id"] = actor
        return headers

    def _open_client(self) -> Any:
        """Build FastMCP ``Client`` with Host JWT and optional SED forward headers."""
        from fastmcp import Client
        from fastmcp.client.transports import StreamableHttpTransport

        auth = self._auth_token()
        forward = self._sed_forward_headers()
        if forward:
            return Client(
                StreamableHttpTransport(self._server_url, headers=forward, auth=auth),
                mode="auto",
            )
        return Client(self._server_url, auth=auth, mode="auto")

    async def list_tools(self) -> list[MCPToolDescriptor]:
        """tools/list with full schemas."""
        return await self._with_retry(self._list_tools_once)

    async def list_tool_summaries(self) -> list[MCPToolSummary]:
        """Discovery cards: full list then strip schemas locally (progressive disclosure)."""
        tools = await self.list_tools()
        return [tool.to_summary() for tool in tools]

    async def call_tool(self, tool_call: MCPToolCall) -> MCPToolResult:
        """tools/call on the remote MCP server."""

        async def _once() -> MCPToolResult:
            return await self._call_tool_once(tool_call)

        return await self._with_retry(_once)

    @staticmethod
    def validate_arguments(
        descriptor: MCPToolDescriptor,
        arguments: dict[str, object],
    ) -> None:
        """Validate arguments against JSON Schema 2020-12."""
        Draft202012Validator(descriptor.input_schema).validate(arguments)

    async def _with_retry(self, operation: Callable[[], Awaitable[T]]) -> T:
        attempts = max(1, int(self._settings.mcp.retry_attempts))
        delay = max(0.0, float(self._settings.mcp.retry_delay))
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(attempts),
            wait=wait_fixed(delay),
            retry=retry_if_exception(_is_transient_mcp_error),
            reraise=True,
        ):
            with attempt:
                return await operation()
        raise RuntimeError("MCP client retry loop exited without result")

    def _timeout_seconds(self, tool_name: str | None = None) -> float:
        """Per-tool timeout from MCP config (050/070: no magic numbers).

        Resolution order: ``server.tool`` → ``tool`` → ``default`` → ``MCP_TIMEOUT_SECONDS``.
        """
        mcp = self._settings.mcp
        resolver = getattr(mcp, "resolve_tool_timeout", None)
        if tool_name is not None and self._server_name is not None and callable(resolver):
            resolved = resolver(self._server_name, tool_name)
            return float(resolved) if isinstance(resolved, (int, float, str)) else float(mcp.timeout_seconds)
        return float(mcp.timeout_seconds)

    async def _list_tools_once(self) -> list[MCPToolDescriptor]:
        logger.debug("mcp.client.list_tools", server_url=self._server_url)
        timeout = self._timeout_seconds()
        lock = await _session_lock_for(self._server_url)
        try:
            # Timeout covers tools/list only — not Streamable HTTP handshake in
            # Client.__aenter__ (startup warm otherwise false-timeouts EDMS).
            async with lock, self._open_client() as client:
                async with asyncio.timeout(timeout):
                    tools = await client.list_tools()
        except TimeoutError as exc:
            raise _timeout_error("tools/list", timeout) from exc
        except Exception as exc:
            raise _map_client_error(exc) from exc
        return [_tool_to_descriptor(tool) for tool in tools]

    async def _call_tool_once(self, tool_call: MCPToolCall) -> MCPToolResult:
        logger.debug(
            "mcp.client.call_tool",
            server_url=self._server_url,
            tool=tool_call.name,
        )
        timeout = self._timeout_seconds(tool_call.name)
        lock = await _session_lock_for(self._server_url)
        try:
            async with lock, self._open_client() as client:
                async with asyncio.timeout(timeout):
                    result = await client.call_tool(tool_call.name, tool_call.arguments)
        except TimeoutError as exc:
            raise _timeout_error(f"tools/call {tool_call.name}", timeout) from exc
        except Exception as exc:
            raise _map_client_error(exc) from exc
        return MCPToolResult(
            content=_content_to_dicts(getattr(result, "content", None)),
            is_error=bool(getattr(result, "is_error", False)),
        )

    async def close(self) -> None:
        """Close the shared health-check HTTP client when owned locally."""
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None


def _map_client_error(exc: BaseException) -> BaseException:
    """Preserve httpx errors; wrap protocol errors as MCPJsonRpcError."""
    if isinstance(exc, (httpx.HTTPError, MCPJsonRpcError)):
        return exc
    message = str(exc) or type(exc).__name__
    return MCPJsonRpcError(JsonRpcError(code=-32000, message=message[:500]))


def _timeout_error(operation: str, timeout_seconds: float) -> MCPJsonRpcError:
    """Typed MCP error for a call that exceeded ``MCP_TIMEOUT_SECONDS`` (050)."""
    return MCPJsonRpcError(
        JsonRpcError(code=-32000, message=f"MCP {operation} timed out after {timeout_seconds:g}s"),
    )


class MCPJsonRpcError(RuntimeError):
    """Protocol / tool error from an MCP server (historical name)."""

    def __init__(self, error: JsonRpcError) -> None:
        self.error = error
        super().__init__(f"MCP JSON-RPC error {error.code}: {error.message}")
