# tests/unit/test_skill_hydrate_search_fallback.py

"""Hydration searches the full index only when the catalog admits it dropped skills.

The trigger is the whole point: a healthy catalog must not produce a single extra MCP
call (latency and ``mcp_tool_calls`` rows for no new information), and a catalog that
lost names must not leave them unreachable (ADR-0016).
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.agents.skill_hydrate import hydrate_skill_references
from palatium_ai.application.tools.executor import ToolExecutor
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.mcp.models import MCPToolResult

_SKILL_BODY = "# Reference\n\nProcedure body.\n"


class _RecordingRegistry:
    """Answers both skill tools and records every tool name it was asked for."""

    def __init__(self, *, search_matches: tuple[str, ...] = ()) -> None:
        self.calls: list[str] = []
        self._search_matches = search_matches

    def list_servers(self) -> list[str]:
        return ["platform"]

    async def list_tools(self, server_name: str) -> list[object]:
        return []

    async def list_tool_summaries(self, server_name: str) -> list[object]:
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> object | None:
        return None

    async def call_tool(
        self,
        server_name: str,
        tool_call: object,
        *,
        allow_unpinned: bool = False,
    ) -> object:
        assert server_name == "platform"
        arguments = getattr(tool_call, "arguments", {})
        tool_name = getattr(tool_call, "name", "")
        self.calls.append(str(tool_name))
        if tool_name == "skill_search":
            return MCPToolResult(
                content=[
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "tool": "skill_search",
                                "query": arguments.get("query"),
                                "total": len(self._search_matches),
                                "returned": len(self._search_matches),
                                "truncated": False,
                                "matches": [{"name": name, "shared": 2} for name in self._search_matches],
                            }
                        ),
                    }
                ],
                is_error=False,
            )
        return MCPToolResult(
            content=[
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "tool": "skill_reference",
                            "name": arguments.get("name"),
                            "kind": "reference",
                            "truncated": False,
                            "content": _SKILL_BODY,
                        }
                    ),
                }
            ],
            is_error=False,
        )


def _config(*tools: str) -> AgentConfig:
    return AgentConfig(name="coder", role="coder", model_tier="mid", allowed_tools=tools)


_OVERFLOW_CATALOG = (
    "Procedural skills (call skill_reference for details):\n"
    "- visible-skill [+ref]: unrelated description about invoices\n"
    "- … +3 more skills omitted by catalog budget; raise SKILLS_CATALOG_MAX_CHARS or split SKILLS_ROOTS"
)

_HEALTHY_CATALOG = (
    "Procedural skills (call skill_reference for details):\n- visible-skill [+ref]: unrelated description about invoices"
)


@pytest.mark.asyncio()
async def test_overflow_catalog_searches_the_full_index_then_hydrates() -> None:
    registry = _RecordingRegistry(search_matches=("meeting-minutes",))
    text = await hydrate_skill_references(
        catalog_text=_OVERFLOW_CATALOG,
        user_text="нужен протокол совещания с решениями и поручениями",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference", "mcp:platform.skill_search")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )
    assert registry.calls == ["skill_search", "skill_reference"]
    assert "skill:meeting-minutes" in text
    assert "Procedure body." in text


@pytest.mark.asyncio()
async def test_healthy_catalog_never_calls_any_tool() -> None:
    """No overflow marker → no search; and no match in the visible row → no reference."""
    registry = _RecordingRegistry(search_matches=("meeting-minutes",))
    text = await hydrate_skill_references(
        catalog_text=_HEALTHY_CATALOG,
        user_text="нужен протокол совещания с решениями и поручениями",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference", "mcp:platform.skill_search")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )
    assert text == ""
    assert registry.calls == []


@pytest.mark.asyncio()
async def test_search_is_skipped_when_the_catalog_already_selected_a_skill() -> None:
    registry = _RecordingRegistry(search_matches=("meeting-minutes",))
    text = await hydrate_skill_references(
        catalog_text=_OVERFLOW_CATALOG,
        user_text="invoices",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference", "mcp:platform.skill_search")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )
    assert registry.calls == ["skill_reference"]
    assert "skill:visible-skill" in text


@pytest.mark.asyncio()
async def test_rbac_denied_search_does_not_break_the_turn() -> None:
    """An agent without the search tool degrades to "no skill", never to an exception."""
    registry = _RecordingRegistry(search_matches=("meeting-minutes",))
    text = await hydrate_skill_references(
        catalog_text=_OVERFLOW_CATALOG,
        user_text="нужен протокол совещания с решениями и поручениями",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )
    assert text == ""
    assert registry.calls == []


@pytest.mark.asyncio()
async def test_empty_user_text_does_not_search() -> None:
    registry = _RecordingRegistry(search_matches=("meeting-minutes",))
    text = await hydrate_skill_references(
        catalog_text=_OVERFLOW_CATALOG,
        user_text="   ",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference", "mcp:platform.skill_search")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )
    assert text == ""
    assert registry.calls == []
