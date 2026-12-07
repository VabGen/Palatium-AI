# src/palatium_ai/application/agents/skill_hydrate.py

"""Load matching procedural skill references via MCP (progressive disclosure L2/L3).

Selection has two tiers, tried in order and never together on a healthy turn:

1. the level-1 catalog string in context (free, deterministic, covers the normal case);
2. ``skill_search`` over the *whole* index — only when the catalog says it left skills
   out. The catalog is the selector's entire world, so an omitted skill is unreachable;
   searching is what makes the catalog's size a prompt-budget decision instead of a
   capability decision (ADR-0016). A catalog that fits never triggers a search: an
   extra MCP call on every turn would cost latency for no new information.
"""

from __future__ import annotations

import json

from typing import TYPE_CHECKING

from palatium_ai.application.tools.executor import ToolExecutor, ToolRbacDenied
from palatium_ai.application.tools.mcp import MCPToolCallOutcome, MCPToolCallParams, call_mcp_tool
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.skills.select import (
    catalog_overflow_count,
    parse_skill_catalog_entries,
    select_skills_by_overlap,
)

if TYPE_CHECKING:
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

logger = get_logger(__name__)

_MAX_SKILLS = 2
_MAX_CHARS_PER_SKILL = 4_000


async def hydrate_skill_references(
    *,
    catalog_text: str,
    user_text: str,
    tool_executor: ToolExecutor,
    mcp_registry: MCPRegistryPort | None,
    context: AgentContext,
    repository: McpToolCallRecorderPort | None = None,
    response_shape: str | None = None,
) -> str:
    """Select skills from the level-1 catalog and load bodies via ``skill_reference``.

    ``response_shape`` is the turn's answer shape: a skill that declares it is reachable
    without sharing a word with the ask (axes, not phrase lists — 055).
    """
    if mcp_registry is None or not catalog_text.strip():
        return ""
    if catalog_text.strip() == "(no procedural skills)":
        return ""
    names = select_skills_by_overlap(
        user_text,
        parse_skill_catalog_entries(catalog_text),
        limit=_MAX_SKILLS,
        response_shape=response_shape,
    )
    if not names:
        names = await _search_omitted_skills(
            catalog_text=catalog_text,
            user_text=user_text,
            tool_executor=tool_executor,
            mcp_registry=mcp_registry,
            context=context,
            repository=repository,
        )
    if not names:
        return ""
    chunks: list[str] = []
    for name in names:
        text = await _fetch_one(
            name=name,
            tool_executor=tool_executor,
            mcp_registry=mcp_registry,
            context=context,
            repository=repository,
        )
        if text:
            chunks.append(f"### skill:{name}\n{text}")
    return "\n\n".join(chunks)


async def _search_omitted_skills(
    *,
    catalog_text: str,
    user_text: str,
    tool_executor: ToolExecutor,
    mcp_registry: MCPRegistryPort,
    context: AgentContext,
    repository: McpToolCallRecorderPort | None,
) -> tuple[str, ...]:
    """Rank the full index when the catalog admits it is incomplete; else nothing.

    The catalog's overflow line is the only honest signal that names are missing. Without
    it, an empty selection means "no skill fits this ask" and searching would burn a tool
    call on every greeting to learn the same thing.
    """
    omitted = catalog_overflow_count(catalog_text)
    if omitted <= 0:
        return ()
    if not user_text.strip():
        return ()
    raw = await _call_platform(
        "skill_search",
        {"query": user_text[:500], "limit": str(_MAX_SKILLS)},
        label=f"search:{omitted}",
        tool_executor=tool_executor,
        mcp_registry=mcp_registry,
        context=context,
        repository=repository,
    )
    names = _names_from_search(raw)
    if names:
        logger.info("skill_hydrate.searched_omitted", omitted=omitted, selected=names)
    return names


def _names_from_search(raw: str) -> tuple[str, ...]:
    """Extract ``matches[].name`` from a ``skill_search`` payload; garbage means nothing."""
    if not raw:
        return ()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(payload, dict) or payload.get("error"):
        return ()
    matches = payload.get("matches")
    if not isinstance(matches, list):
        return ()
    names: list[str] = []
    for match in matches[:_MAX_SKILLS]:
        name = match.get("name") if isinstance(match, dict) else None
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(names)


async def _fetch_one(
    *,
    name: str,
    tool_executor: ToolExecutor,
    mcp_registry: MCPRegistryPort,
    context: AgentContext,
    repository: McpToolCallRecorderPort | None,
) -> str:
    raw = await _call_platform(
        "skill_reference",
        {"name": name},
        label=name,
        tool_executor=tool_executor,
        mcp_registry=mcp_registry,
        context=context,
        repository=repository,
    )
    return _content_from_payload(raw, skill_name=name)


async def _call_platform(
    tool_name: str,
    arguments: dict[str, object],
    *,
    label: str,
    tool_executor: ToolExecutor,
    mcp_registry: MCPRegistryPort,
    context: AgentContext,
    repository: McpToolCallRecorderPort | None,
) -> str:
    """One RBAC-checked call against the host-local ``platform`` MCP server."""
    params = MCPToolCallParams(
        server_name="platform",
        tool_name=tool_name,
        arguments=arguments,
        actor_user_id=(context.user_id or "").strip(),
        actor_org_id=(context.org_id or "").strip(),
        actor_thread_id=context.thread_id,
    )

    async def _handle(payload: MCPToolCallParams) -> MCPToolCallOutcome:
        return await call_mcp_tool(
            payload,
            mcp_registry,
            conversation_id=context.thread_id,
            repository=repository,
        )

    outcome = await tool_executor.try_execute(
        "mcp.call",
        params,
        _handle,
        context=context,
    )
    if isinstance(outcome, ToolRbacDenied):
        logger.warning("skill_hydrate.rbac_denied", skill=label, message=outcome.message)
        return ""
    if outcome.is_error:
        return ""
    return _text_from_outcome(outcome)


def _text_from_outcome(outcome: MCPToolCallOutcome) -> str:
    if not outcome.content:
        return ""
    raw = outcome.content[0].get("text")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    return raw


def _content_from_payload(raw: str, *, skill_name: str) -> str:
    if not raw:
        return ""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:_MAX_CHARS_PER_SKILL]
    if not isinstance(payload, dict):
        return raw[:_MAX_CHARS_PER_SKILL]
    if payload.get("error"):
        logger.warning("skill_hydrate.tool_error", skill=skill_name, error=payload.get("error"))
        return ""
    body = payload.get("content")
    if not isinstance(body, str):
        return ""
    return body[:_MAX_CHARS_PER_SKILL]
