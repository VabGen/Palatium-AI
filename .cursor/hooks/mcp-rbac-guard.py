#!/usr/bin/env python
"""beforeMCPExecution — product MCP RBAC (070). IDE tooling passes through.

Decision order (first match wins):

1. read tools from the closed 070 list -> ``allow``;
2. mutation tools -> ``ask`` (HITL card, 020);
3. product servers (``platform``/``edms``/``analytics``) with any other tool -> ``deny``;
4. everything else is Cursor IDE tooling (Figma, browser, …) -> ``allow``: those calls never
   reach the platform and are outside the product RBAC boundary.

Cursor reports the server as ``mcp_server_name``; the previous revision read ``server_name``
and therefore saw an empty string, which turned every unknown product tool into ``allow``.
Tool names may arrive as ``MCP:<tool>`` for HTTP servers, so the prefix is stripped before
matching.

Contract: this is a permission hook. Every path prints one JSON object; any internal error
emits ``deny`` — for a write-capable boundary, fail-closed beats a silent hole (020).
"""

from __future__ import annotations

import json
import sys

READ_TOOLS = frozenset(
    {
        "search_knowledge",
        "search_memory",
        "explain_belief",
        "memory_audit",
        "graph_query",
        "skill_reference",
        "web_fallback",
        "read_attachment",
    }
)

ASK_TOOLS = frozenset(
    {
        "save_memory",
        "forget_memory",
        "extract_transcript_memories",
        "memory_verify",
        "skill_manage",
        "ingest_document",
    }
)

# Product-runtime MCP only. Everything else is Cursor IDE tooling.
PRODUCT_SERVERS = frozenset({"platform", "edms", "analytics"})

_MCP_PREFIX = "MCP:"


def _emit(obj: dict[str, object]) -> None:
    """Write the permission decision as ASCII-safe JSON (Windows-safe)."""
    sys.stdout.write(json.dumps(obj, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.flush()


def _normalize_tool(raw: str) -> str:
    """Strip the transport prefix Cursor adds for HTTP MCP servers."""
    return raw.removeprefix(_MCP_PREFIX)


def _decide(tool: str, server: str) -> dict[str, object]:
    """Return the permission payload for a normalized tool/server pair."""
    if tool in READ_TOOLS:
        return {"permission": "allow"}

    if tool in ASK_TOOLS:
        return {
            "permission": "ask",
            "agent_message": f"Инструмент {tool} требует HITL-подтверждения по политике платформы (020).",
            "user_message": f"Агент запрашивает вызов критичного инструмента: {tool}",
        }

    if server not in PRODUCT_SERVERS:
        return {"permission": "allow"}

    return {
        "permission": "deny",
        "agent_message": (
            f"Инструмент {tool} (сервер {server}) отсутствует в закрытом перечне 070-mcp-tools.mdc — deny by default."
        ),
        "user_message": f"Заблокирован вызов неизвестного инструмента: {tool}",
    }


def main() -> int:
    """Read the hook payload and print the RBAC decision."""
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        _emit(
            {
                "permission": "deny",
                "agent_message": "mcp-rbac-guard: невалидный JSON на stdin — fail-closed (020).",
                "user_message": "Вызов MCP-инструмента заблокирован: guard безопасности недоступен.",
            }
        )
        return 0

    if not isinstance(payload, dict):
        payload = {}

    tool = _normalize_tool(str(payload.get("tool_name") or ""))
    server = str(payload.get("mcp_server_name") or payload.get("server_name") or "")
    _emit(_decide(tool, server))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001  # permission hook: fail-closed, never silent
        _emit(
            {
                "permission": "deny",
                "agent_message": "mcp-rbac-guard упал — fail-closed (020).",
                "user_message": "Вызов MCP-инструмента заблокирован: guard безопасности упал.",
            }
        )
