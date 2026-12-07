# scripts/edms_s_fixture_registry.py

"""Runner-only MCP registry that replays the frozen S fixtures instead of dialing SED.

Why a script, not product code: the product must never ship a fixture path. This module
implements ``MCPRegistryPort`` over two things that are both real:

* descriptors/summaries come from the **actual** FastMCP registration
  (``mcp_servers.edms.edms_adapter.server.mcp``), so tool selection scores the same text
  the product scores;
* payloads come from ``tests/fixtures/edms_s/sed_payloads.json`` (sanitized; no live SED,
  no secrets), one envelope per ``transport`` key of the case.

Fail-closed: a call with no remaining fixture raises ``McpServerUnavailableError`` instead
of inventing a result — the same stance as ``OfflineMcpRegistry``.
"""

from __future__ import annotations

import json

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from palatium_ai.domain.mcp.models import (
    MCPToolCall,
    MCPToolDescriptor,
    MCPToolResult,
    MCPToolSummary,
)
from palatium_ai.domain.ports.mcp import McpServerUnavailableError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.domain.mcp.agent_s_eval import AgentSCase

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "edms_s" / "sed_payloads.json"
SERVER = "edms"


@dataclass(frozen=True, slots=True)
class ReplayedCall:
    """One served tool call (fixture key, tool, arguments) — the observed tool path."""

    fixture: str
    tool: str
    arguments: dict[str, object]


@dataclass(slots=True)
class FixtureBook:
    """All envelopes from the frozen fixture file, addressed by transport key."""

    entries: dict[str, dict[str, Any]]

    @classmethod
    def load(cls, path: Path = FIXTURES) -> FixtureBook:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(entries=dict(raw["transport"]))


def _as_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    if isinstance(value, float):
        return int(value)
    return default


def _paged_envelope(entry: dict[str, Any], arguments: dict[str, object]) -> dict[str, Any]:
    """Materialize one page from a ``paged`` fixture (0-based page, adapter's own shape)."""
    spec = entry["paged"]
    all_hits = list(spec.get("all_hits") or ())
    size = _as_int(arguments.get("size"), _as_int(spec.get("size"), 5))
    size = size if size > 0 else _as_int(spec.get("size"), 5)
    page = max(_as_int(arguments.get("page"), 0), 0)
    start = page * size
    hits = all_hits[start : start + size]
    total = _as_int(spec.get("total"), len(all_hits))
    return {
        "stub": True,
        "tool": entry["tool"],
        "query": arguments.get("query") or spec.get("query") or "",
        "hits": hits,
        "total": total,
        "returned": len(hits),
        "truncated": start + len(hits) < total,
        "page": page,
        "max_hits": size,
        "next_steps": [entry["tool"]] if start + len(hits) < total else [],
    }


def _envelope(entry: dict[str, Any], arguments: dict[str, object]) -> dict[str, Any]:
    if "paged" in entry:
        return _paged_envelope(entry, arguments)
    payload = entry.get("payload")
    if not isinstance(payload, dict):
        raise McpServerUnavailableError(SERVER, detail=f"fixture {entry!r} has no payload")
    return payload


def _property_names(input_schema: dict[str, object]) -> tuple[str, ...]:
    """Top-level property names of a JSON schema, tolerant of a missing/non-dict block."""
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        return ()
    return tuple(str(key) for key in properties)


def _uuids(value: object) -> set[str]:
    import re

    text = json.dumps(value, ensure_ascii=False)
    return {
        match.group(0).lower()
        for match in re.finditer(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text)
    }


@dataclass(slots=True)
class FixtureMcpRegistry:
    """``MCPRegistryPort`` over the real EDMS descriptors + frozen payload replay."""

    book: FixtureBook
    calls: list[ReplayedCall] = field(default_factory=list)
    observed_ids: set[str] = field(default_factory=set)
    #: Transport keys not yet served for the current case, in fixture order.
    _queue: list[str] = field(default_factory=list)
    #: Keys already served for the current case (repeat read = same payload).
    _served: list[str] = field(default_factory=list)
    #: Every UUID the case's own fixtures mention: the entity universe of this case.
    _case_ids: set[str] = field(default_factory=set)
    _descriptors: dict[str, MCPToolDescriptor] = field(default_factory=dict)

    async def _load_descriptors(self) -> None:
        if self._descriptors:
            return
        from mcp_servers.edms.edms_adapter.server import mcp as server

        for tool in await server.list_tools():
            schema = dict(getattr(tool, "parameters", None) or {})
            self._descriptors[str(tool.name)] = MCPToolDescriptor(
                name=str(tool.name),
                description=str(getattr(tool, "description", "") or ""),
                input_schema=schema,
            )

    # --- case binding ---------------------------------------------------------

    def bind_case(self, case: AgentSCase) -> None:
        """Reset per-case state: the fixture queue follows the case's declared order."""
        self.calls.clear()
        self.observed_ids.clear()
        self._served.clear()
        self._queue = [key for key in case.transport if key in self.book.entries]
        ids: set[str] = set()
        for key in self._queue:
            ids |= _uuids(self.book.entries[key])
        self._case_ids = ids

    # --- MCPRegistryPort ------------------------------------------------------

    def list_servers(self) -> list[str]:
        return [SERVER]

    async def list_tools(self, server_name: str) -> list[MCPToolDescriptor]:
        _ = server_name
        await self._load_descriptors()
        return list(self._descriptors.values())

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        _ = server_name
        await self._load_descriptors()
        return [
            MCPToolSummary(
                name=descriptor.name,
                description=descriptor.description,
                property_names=_property_names(descriptor.input_schema),
            )
            for descriptor in self._descriptors.values()
        ]

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        _ = server_name
        await self._load_descriptors()
        return self._descriptors.get(tool_name)

    def _take(self, tool_name: str) -> str:
        """Next envelope for this tool: declared → replay → same-entity → fail closed.

        Fail-closed at every step: a tool the case never led the model to gets no invented
        envelope, and an exhausted foreign tool never silently serves someone else's
        payload (which would grade an answer the SED never produced).
        """
        for index, key in enumerate(self._queue):
            if self.book.entries[key]["tool"] == tool_name:
                return self._queue.pop(index)
        for key in reversed(self._served):
            if self.book.entries[key]["tool"] == tool_name:
                return key
        # Same entity, not declared in the case: a live SED would answer with that row
        # (e.g. get_document after a UUID the case itself supplied). Exactly one match.
        matches = [
            key for key, entry in self.book.entries.items() if entry["tool"] == tool_name and _uuids(entry) & self._case_ids
        ]
        if len(matches) == 1:
            return matches[0]
        raise McpServerUnavailableError(
            SERVER,
            detail=(f"no fixture for {tool_name!r} in this case (declared+replay+same-entity: {len(matches)} candidates)"),
        )

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        if server_name != SERVER:
            raise McpServerUnavailableError(server_name, detail="this registry only serves edms")
        key = self._take(tool_call.name)
        if key not in self._served:
            self._served.append(key)
        payload = _envelope(self.book.entries[key], tool_call.arguments)
        self.calls.append(ReplayedCall(fixture=key, tool=tool_call.name, arguments=dict(tool_call.arguments)))
        self.observed_ids.update(_uuids(payload))
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            is_error="error" in payload,
        )


def tool_sequence(calls: Sequence[ReplayedCall]) -> tuple[str, ...]:
    return tuple(call.tool for call in calls)
