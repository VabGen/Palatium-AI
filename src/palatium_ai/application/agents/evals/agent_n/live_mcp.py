# src/palatium_ai/application/agents/evals/agent_n/live_mcp.py

"""Stub EDMS (+ platform read_attachment) MCP registry for Agent-N live harness.

Never dials SED. Schemas match Host pins so ToolPolicy accepts calls. Tool results
are synthetic fixtures only (DocxParser-extracted contract body / empty search).
"""

from __future__ import annotations

import json

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from palatium_ai.domain.mcp.external_schemas import (
    EDMS_GET_CURRENT_USER_SCHEMA,
    EDMS_GET_DOCUMENT_SCHEMA,
    EDMS_SEARCH_DOCUMENTS_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary
from palatium_ai.domain.mcp.platform_schemas import PLATFORM_READ_ATTACHMENT_SCHEMA
from palatium_ai.domain.mcp.tool_policy import assert_platform_pin_for_call
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output

#: Stable synthetic document id used when search is configured to return a hit.
SYNTHETIC_DOCUMENT_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SYNTHETIC_ATTACHMENT_ID = UUID("11111111-2222-3333-4444-555555555555")
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DEFAULT_DOCX_FILENAME = "Договор_оказания_услуг.docx"

_SearchMode = Literal["empty", "hit"]


@dataclass(slots=True)
class AgentNToolCallRecord:
    """One stub MCP invocation (name only — no SED payloads in logs)."""

    server_name: str
    tool_name: str
    arguments: dict[str, object]


@dataclass(slots=True)
class AgentNStubMcpRegistry:
    """Fail-closed except for pinned Agent-N tools; never invents live SED traffic."""

    me: dict[str, object]
    #: Already DocxParser-extracted (or plain) body — same fence text as AttachmentService.
    contract_text: str
    attachment_id: UUID = SYNTHETIC_ATTACHMENT_ID
    document_id: str = SYNTHETIC_DOCUMENT_ID
    filename: str = DEFAULT_DOCX_FILENAME
    mime_type: str = DOCX_MIME
    #: N6b empty / N6a hit — split from legacy N6 grader defect.
    search_mode: _SearchMode = "empty"
    calls: list[AgentNToolCallRecord] = field(default_factory=list)

    def list_servers(self) -> list[str]:
        return ["edms", "platform"]

    async def list_tools(self, server_name: str) -> list[MCPToolDescriptor]:
        return list(self._descriptors(server_name).values())

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        return [tool.to_summary() for tool in self._descriptors(server_name).values()]

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        return self._descriptors(server_name).get(tool_name)

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        descriptor = await self.get_tool(server_name, tool_call.name)
        if descriptor is None:
            msg = f"agent-n stub has no tool {tool_call.name!r} on {server_name!r}"
            raise ValueError(msg)
        assert_platform_pin_for_call(
            descriptor,
            server_name=server_name,
            allow_unpinned=allow_unpinned,
        )
        self.calls.append(
            AgentNToolCallRecord(
                server_name=server_name,
                tool_name=tool_call.name,
                arguments=dict(tool_call.arguments),
            )
        )
        payload = self._dispatch(server_name, tool_call.name, tool_call.arguments)
        return MCPToolResult(content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}])

    def tool_names_called(self) -> tuple[str, ...]:
        return tuple(record.tool_name for record in self.calls)

    def reset_calls(self) -> None:
        self.calls.clear()

    def search_was_empty(self) -> bool:
        return self.search_mode == "empty" and any(
            record.tool_name == "search_documents" for record in self.calls
        )

    def _descriptors(self, server_name: str) -> dict[str, MCPToolDescriptor]:
        if server_name == "edms":
            return {
                "get_current_user": MCPToolDescriptor(
                    name="get_current_user",
                    description=(
                        "Return the current SED user card (synthetic me for Agent-N). "
                        "firstName lastName displayName employee identity."
                    ),
                    input_schema=dict(EDMS_GET_CURRENT_USER_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "search_documents": MCPToolDescriptor(
                    name="search_documents",
                    description=(
                        "Search SED documents by free text query, correspondent name, "
                        "reg number, category. Returns document hits for Ромашка contracts."
                    ),
                    input_schema=dict(EDMS_SEARCH_DOCUMENTS_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "get_document": MCPToolDescriptor(
                    name="get_document",
                    description=(
                        "Load one SED document card by exact document_id from a prior search. "
                        "Returns title, status, correspondent, attachments summary."
                    ),
                    input_schema=dict(EDMS_GET_DOCUMENT_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
            }
        if server_name == "platform":
            return {
                "read_attachment": MCPToolDescriptor(
                    name="read_attachment",
                    description=(
                        "Read an already-uploaded attachment by attachment_id. "
                        "Returns fenced extracted text for the contract body."
                    ),
                    input_schema=dict(PLATFORM_READ_ATTACHMENT_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
            }
        return {}

    def _dispatch(self, server_name: str, tool_name: str, arguments: dict[str, object]) -> dict[str, object]:
        if server_name == "edms" and tool_name == "get_current_user":
            return {
                "stub": True,
                "tool": "get_current_user",
                "_synthetic": True,
                "user": dict(self.me),
            }
        if server_name == "edms" and tool_name == "search_documents":
            if self.search_mode == "empty":
                return {
                    "stub": True,
                    "tool": "search_documents",
                    "_synthetic": True,
                    "query": str(arguments.get("query") or ""),
                    "total": 0,
                    "hits": [],
                    "page": 0,
                }
            return {
                "stub": True,
                "tool": "search_documents",
                "_synthetic": True,
                "query": str(arguments.get("query") or ""),
                "total": 1,
                "hits": [
                    {
                        "document_id": self.document_id,
                        "title": "Договор поставки № ДГ-87/26 (_synthetic)",
                        "reg_number": "ДГ-87/26",
                        "correspondent": {"name": "ООО «Ромашка»"},
                        "status": "REGISTERED",
                    }
                ],
                "page": 0,
            }
        if server_name == "edms" and tool_name == "get_document":
            doc_id = str(arguments.get("document_id") or "").strip()
            if doc_id and doc_id != self.document_id:
                return {
                    "stub": True,
                    "tool": "get_document",
                    "_synthetic": True,
                    "error": "sed_not_found",
                    "document_id": doc_id,
                }
            return {
                "stub": True,
                "tool": "get_document",
                "_synthetic": True,
                "document_id": self.document_id,
                "document": {
                    "document_id": self.document_id,
                    "title": "Договор поставки № ДГ-87/26",
                    "status": "REGISTERED",
                    "category": "CONTRACT",
                    "reg_number": "ДГ-87/26",
                    "correspondent": {"id": "corr-synth-1", "name": "ООО «Ромашка»"},
                },
                "attachments_summary": {
                    "count": 1,
                    "items": [
                        {
                            "attachment_id": str(self.attachment_id),
                            "name": self.filename,
                        }
                    ],
                    "truncated": False,
                },
                "next_steps": ["list_document_attachments", "download_document_attachment"],
            }
        if server_name == "platform" and tool_name == "read_attachment":
            att_id = str(arguments.get("attachment_id") or "").strip()
            body = self.contract_text
            fenced = wrap_untrusted_tool_output(
                body,
                source=f"attachment:{self.attachment_id}:{self.filename}",
            )
            return {
                "tool": "read_attachment",
                "attachment_id": att_id or str(self.attachment_id),
                "filename": self.filename,
                "mime_type": self.mime_type,
                "truncated": False,
                "offset": 0,
                "total_chars": len(body),
                "ocr_applied": False,
                "ocr_cached": False,
                "ocr_engine": None,
                "extract_status": "ok",
                "notice": None,
                "fenced_text": fenced,
            }
        msg = f"unhandled stub tool {server_name}.{tool_name}"
        raise ValueError(msg)


__all__ = [
    "DEFAULT_DOCX_FILENAME",
    "DOCX_MIME",
    "SYNTHETIC_ATTACHMENT_ID",
    "SYNTHETIC_DOCUMENT_ID",
    "AgentNStubMcpRegistry",
    "AgentNToolCallRecord",
]
