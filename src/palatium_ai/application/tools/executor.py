# src/palatium_ai/application/tools/executor.py

"""RBAC-исполнитель инструментов агента."""

from __future__ import annotations

import time

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, TypeVar

import structlog

from pydantic import BaseModel, Field

from palatium_ai.application.tools.mcp import MCPToolCallParams
from palatium_ai.core.exceptions import ToolNotAllowedError
from palatium_ai.core.logging.context import trace_id_var, turn_id_var
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.core.observability.gen_ai import tool_span
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.mcp.tool_policy import is_tool_invocation_allowed

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.agents.contracts import AgentContext

logger = structlog.get_logger(__name__)

P = TypeVar("P", bound="BaseModel")
R = TypeVar("R", bound="BaseModel")


class ToolRbacDenied(BaseModel):
    """Structured RBAC denial (070/030.8) — не исключение."""

    model_config = {"frozen": True}

    tool_name: str
    agent_name: str
    agent_role: str
    allowed_tools: tuple[str, ...]
    reason: Literal["not_in_allow_list"] = "not_in_allow_list"
    message: str = Field(default="")


class ToolExecutor:
    """Проверяет RBAC allow-list до вызова инструмента."""

    def __init__(self, agent_config: AgentConfig) -> None:
        self._config = agent_config
        self._allowed = frozenset(agent_config.allowed_tools)

    @traceable(name="tool_executor.try_execute")
    async def try_execute(
        self,
        tool_name: str,
        params: P,
        handler: Callable[[P], Awaitable[R]],
        context: AgentContext | None = None,
    ) -> R | ToolRbacDenied:
        """Вызывает handler только если tool_name ∈ allowed_tools; иначе ToolRbacDenied."""
        conversation_id = context.thread_id if context is not None else self._config.name
        correlation = _tool_correlation_fields()
        server_name, mcp_tool_name = _mcp_identity(params)
        if not is_tool_invocation_allowed(
            self._allowed,
            tool_name=tool_name,
            server_name=server_name,
            mcp_tool_name=mcp_tool_name,
        ):
            # SPEC-006 §5: a denied call gets a span too — otherwise the only trace of a
            # refusal is a log line, and the tool tree shows calls that never happened.
            with tool_span(tool_name=tool_name, mcp_server=server_name or "", rbac_decision="deny"):
                logger.warning(
                    "tool.rbac.denied",
                    tool_name=tool_name,
                    server_name=server_name,
                    mcp_tool_name=mcp_tool_name,
                    agent=self._config.name,
                    allowed_tools=sorted(self._allowed),
                    **correlation,
                )
                await _write_audit_event(
                    conversation_id=conversation_id,
                    event="permission_denied",
                    metadata={
                        "agent": self._config.name,
                        "tool_name": tool_name,
                        "server_name": server_name or "",
                        "mcp_tool_name": mcp_tool_name or "",
                        **correlation,
                    },
                )
            agent_metrics.record_rbac_denied(self._config.role, tool_name)
            return ToolRbacDenied(
                tool_name=tool_name,
                agent_name=self._config.name,
                agent_role=self._config.role,
                allowed_tools=self._config.allowed_tools,
                message=f"Tool '{tool_name}' is not in agent allow-list",
            )

        logger.debug(
            "tool.rbac.allowed",
            tool_name=tool_name,
            server_name=server_name,
            mcp_tool_name=mcp_tool_name,
            agent=self._config.name,
            **correlation,
        )
        await _write_audit_event(
            conversation_id=conversation_id,
            event="tool_rbac_allowed",
            metadata={
                "agent": self._config.name,
                "tool_name": tool_name,
                "server_name": server_name or "",
                "mcp_tool_name": mcp_tool_name or "",
                **correlation,
            },
        )
        started = time.perf_counter()
        with tool_span(tool_name=tool_name, mcp_server=server_name or "", rbac_decision="allow"):
            try:
                result = await handler(params)
            except Exception:
                agent_metrics.record_tool_call(
                    agent_type=self._config.role,
                    tool_name=tool_name,
                    outcome="error",
                    duration_seconds=time.perf_counter() - started,
                )
                raise
            agent_metrics.record_tool_call(
                agent_type=self._config.role,
                tool_name=tool_name,
                outcome="success",
                duration_seconds=time.perf_counter() - started,
            )
            return result

    @traceable(name="tool_executor.execute")
    async def execute(
        self,
        tool_name: str,
        params: P,
        handler: Callable[[P], Awaitable[R]],
        context: AgentContext | None = None,
    ) -> R:
        """Legacy API: raises ToolNotAllowedError on denial (prefer try_execute)."""
        outcome = await self.try_execute(tool_name, params, handler, context=context)
        if isinstance(outcome, ToolRbacDenied):
            raise ToolNotAllowedError(tool_name, self._config.allowed_tools)
        return outcome


def _mcp_identity(params: BaseModel) -> tuple[str | None, str | None]:
    if isinstance(params, MCPToolCallParams):
        return params.server_name, params.tool_name
    return None, None


def _tool_correlation_fields() -> dict[str, str]:
    """Explicit run correlation for tool logs/audit (040; complements structlog binders)."""
    fields: dict[str, str] = {}
    trace_id = trace_id_var.get()
    turn_id = turn_id_var.get()
    if trace_id:
        fields["trace_id"] = trace_id
    if turn_id:
        fields["turn_id"] = turn_id
    return fields


async def _write_audit_event(
    *,
    conversation_id: str,
    event: str,
    metadata: dict[str, str],
) -> None:
    """Пишет tamper-evident audit event для RBAC-решений."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    await get_audit_logger().append_async(
        timestamp=timestamp,
        conversation_id=conversation_id,
        event=event,
        metadata=metadata,
    )
