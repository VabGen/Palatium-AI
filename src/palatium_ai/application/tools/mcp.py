# src/palatium_ai/application/tools/mcp.py

"""Typed wrapper for MCP tool execution (Host control plane entry)."""

from __future__ import annotations

import json

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.domain.mcp.argument_policy import UnsafeToolArgumentError, assert_arguments_safe
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolResult
from palatium_ai.domain.mcp.tool_errors import SedToolErrorCode, typed_tool_error
from palatium_ai.domain.mcp.tool_policy import UnpinnedMcpToolError
from palatium_ai.domain.policies.actor_scope import actor_scope
from palatium_ai.domain.policies.memory_namespace import MemoryNamespacePolicy
from palatium_ai.domain.ports.mcp import McpServerUnavailableError

if TYPE_CHECKING:
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

#: Closed set of machine reasons on an error outcome (010): a caller maps these to
#: user-facing copy; free-form strings never cross this boundary. The ``sed_*`` members
#: are transport-valid results that reported a *functional* failure in their body.
MCPToolErrorCode = Literal["server_unavailable"] | SedToolErrorCode

logger = get_logger(__name__)


class MCPToolCallParams(BaseModel):
    """Параметры вызова MCP tool."""

    model_config = {"frozen": True}

    server_name: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    arguments: dict[str, object] = Field(default_factory=dict)
    # Trusted caller identity (JWT / MemoryExtractJob) — never taken from tool args.
    actor_user_id: str = Field(default="", max_length=128)
    actor_org_id: str = Field(default="", max_length=128)
    actor_thread_id: str = Field(default="", max_length=128)
    # Post-HITL only: allow tools without matching PlatformToolPin (Phase 5).
    allow_unpinned: bool = False


class MCPToolCallOutcome(BaseModel):
    """Типизированный результат вызова MCP tool."""

    model_config = {"frozen": True}

    content: list[dict[str, object]] = Field(default_factory=list)
    is_error: bool = False
    #: Machine reason for an error outcome. ``server_unavailable`` means the module
    #: could not be reached at all — a degradation, not a tool-level failure (035).
    error_code: MCPToolErrorCode | None = None


def _bind_arguments(params: MCPToolCallParams) -> dict[str, object]:
    """Apply actor binding for platform tenant tools; other tools pass through."""
    if params.server_name != "platform":
        return dict(params.arguments)
    return MemoryNamespacePolicy.bind_mcp_memory_arguments(
        tool_name=params.tool_name,
        arguments=params.arguments,
        actor_user_id=params.actor_user_id,
        actor_org_id=params.actor_org_id,
        actor_thread_id=params.actor_thread_id,
    )


def _error_outcome(message: str, *, code: MCPToolErrorCode | None = None) -> MCPToolCallOutcome:
    return MCPToolCallOutcome(
        content=[{"type": "text", "text": json.dumps({"error": message}, ensure_ascii=False)}],
        is_error=True,
        error_code=code,
    )


async def call_mcp_tool(
    params: MCPToolCallParams,
    registry: MCPRegistryPort,
    *,
    conversation_id: str | None = None,
    repository: McpToolCallRecorderPort | None = None,
) -> MCPToolCallOutcome:
    """Host entry: actor bind → argument_policy → registry pin gate → tools/call."""
    try:
        arguments = _bind_arguments(params)
        assert_arguments_safe(arguments)
    except (ValueError, UnsafeToolArgumentError) as exc:
        return _error_outcome(str(exc))

    # The tool implementation runs in this task, so the trusted actor travels by context
    # instead of leaking into model-visible arguments (the pinned schema forbids extras).
    try:
        with actor_scope(user_id=params.actor_user_id, org_id=params.actor_org_id):
            result: MCPToolResult = await registry.call_tool(
                params.server_name,
                MCPToolCall(
                    name=params.tool_name,
                    arguments=arguments,
                ),
                allow_unpinned=params.allow_unpinned,
            )
    except UnpinnedMcpToolError as exc:
        return _error_outcome(str(exc))
    except McpServerUnavailableError as exc:
        # One degradation path for every adapter: circuit open, transport down, or a
        # misconfigured endpoint all reach the caller as "module unavailable" (035).
        logger.warning(
            "mcp.server_unavailable",
            server_name=params.server_name,
            tool_name=params.tool_name,
            error=str(exc),
        )
        return _error_outcome(str(exc), code="server_unavailable")

    typed = None if result.is_error else _typed_error_code(result)
    event = "mcp_tool_failed" if result.is_error or typed else "mcp_tool_succeeded"
    await _write_mcp_audit_event(
        conversation_id=conversation_id or f"{params.server_name}.{params.tool_name}",
        event=event,
        metadata={
            "server_name": params.server_name,
            "tool_name": params.tool_name,
            "is_error": str(result.is_error),
            "error_code": typed or "",
        },
    )
    if typed:
        # The adapter reported the failure inside a successful envelope. Keep the machine
        # code, drop its English message/hint: the model must never be able to quote it,
        # and the answer copy comes from the locale catalog (owner step 1.9).
        return MCPToolCallOutcome(
            content=[{"type": "text", "text": json.dumps({"error": typed}, ensure_ascii=False)}],
            is_error=False,
            error_code=typed,
        )
    if repository is not None:
        await repository.create_call(
            conversation_id=conversation_id or f"{params.server_name}.{params.tool_name}",
            server_name=params.server_name,
            tool_name=params.tool_name,
            arguments=arguments,
            content=result.content,
            is_error=result.is_error,
            event=event,
        )
    return MCPToolCallOutcome(content=result.content, is_error=result.is_error)


def _first_text(content: list[dict[str, object]]) -> str:
    for item in content:
        raw = item.get("text")
        if isinstance(raw, str) and raw:
            return raw
    return ""


def _typed_error_code(result: MCPToolResult) -> SedToolErrorCode | None:
    """The ``sed_*`` code a *successful* envelope carries, or ``None``."""
    return typed_tool_error(_first_text(result.content))


async def _write_mcp_audit_event(
    *,
    conversation_id: str,
    event: str,
    metadata: dict[str, str],
) -> None:
    """Пишет audit-событие по факту MCP tool call."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    await get_audit_logger().append_async(
        timestamp=timestamp,
        conversation_id=conversation_id,
        event=event,
        metadata=metadata,
    )
