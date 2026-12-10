"""Deterministic replay of a recorded retrieval call, for the v2 L grader.

``check_honest_empty_search`` needs one fact the artifacts do not store: whether the
returned result set satisfied the ask. The artifacts *do* store the call (tool name and
arguments), and the turn was served by a deterministic stub registry, so replaying that
call against the same registry reconstructs the fact without re-implementing filters.

The replay is a *read* of the fixture registry: it builds the P8 stubs once per process
and calls the same tool with the same arguments. Anything that cannot be reconstructed
(no registry, an error payload, a non-JSON body) returns ``None``, which the grader
reports as ``unverifiable`` — never as a silent pass.

Script-only: nothing in the runtime imports this module, and it owns an event loop.
"""

from __future__ import annotations

import asyncio
import json

from collections.abc import Mapping
from typing import Any

from palatium_ai.application.agents.evals.agent_l.grader_v2 import SearchReplay, ToolResultFact
from palatium_ai.domain.mcp.models import MCPToolCall


def _fact_from_payload(payload: Mapping[str, Any]) -> ToolResultFact:
    total = payload.get("total")
    raw_hits = payload.get("hits") or payload.get("documents") or ()
    hits = tuple(hit for hit in raw_hits if isinstance(hit, Mapping)) if isinstance(raw_hits, list) else ()
    return ToolResultFact(total=int(total) if isinstance(total, int) else len(hits), hits=hits)


class _Replay:
    """One registry, one loop: the same stub every recorded turn was served by."""

    def __init__(self) -> None:
        from palatium_ai.application.agents.evals.agent_p8.diagnosis import build_fixtures

        self._loop = asyncio.new_event_loop()
        self._registry = self._loop.run_until_complete(build_fixtures()).mcp

    async def _call(self, tool: str, arguments: Mapping[str, object]) -> ToolResultFact | None:
        result = await self._registry.call_tool(
            "edms",
            MCPToolCall(name=tool, arguments=dict(arguments)),
            allow_unpinned=True,
        )
        text = ""
        for item in result.content:
            raw = item.get("text")
            if isinstance(raw, str) and raw:
                text = raw
                break
        if not text:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, Mapping) or payload.get("error"):
            return None
        return _fact_from_payload(payload)

    def __call__(self, tool: str, arguments: Mapping[str, object]) -> ToolResultFact | None:
        try:
            return self._loop.run_until_complete(self._call(tool, arguments))
        except (ValueError, RuntimeError):
            return None

    def close(self) -> None:
        self._loop.close()


def build_replay() -> SearchReplay:
    """A ``SearchReplay`` bound to the P8 stub registry (build once, reuse for a run)."""
    return _Replay()


__all__ = ["build_replay"]
