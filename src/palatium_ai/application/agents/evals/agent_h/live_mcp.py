# src/palatium_ai/application/agents/evals/agent_h/live_mcp.py

"""Stub EDMS (+ platform ``read_attachment``) registry for the H1–H20 harness.

Never dials SED. Schemas match the Host pins so ``ToolPolicy`` accepts the calls; every
result is synthetic. Unlike the N stub (one contract), H serves a *set* of documents:
the model must search, pick the right card and read the right attachment — the two
look-alike contracts (H11) and the corrupt card (H10) depend on that.
"""

from __future__ import annotations

import json

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid5

from palatium_ai.domain.mcp.external_schemas import (
    EDMS_GET_CURRENT_USER_SCHEMA,
    EDMS_GET_DOCUMENT_SCHEMA,
    EDMS_SEARCH_DOCUMENTS_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary
from palatium_ai.domain.mcp.platform_schemas import PLATFORM_READ_ATTACHMENT_SCHEMA
from palatium_ai.domain.mcp.tool_policy import assert_platform_pin_for_call
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.researcher_observation import EXTRACTION_NOTICE_MARK

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.domain.mcp.agent_h_eval import HDocKind, HDocSpec

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

#: Namespace for deterministic synthetic ids (same key -> same id across runs).
_H_ID_NS = UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")

_EMPTY_NOTICE = (
    f"{EXTRACTION_NOTICE_MARK}\n"
    "Текст не извлечён: Tesseract и LLM Vision недоступны или не дали результата. "
    "Файл остаётся в хранилище; повторите позже или загрузите текстовую версию."
)
_MISSING_TEXT_NOTICE = (
    "> [!CAUTION]\n"
    f"{EXTRACTION_NOTICE_MARK}\n"
    "Текст не извлечён. Файл доступен для чтения по требованию.\n"
    "attachment_id: {attachment_id}\n"
    'Вызови platform.read_attachment(attachment_id="{attachment_id}") — '
    "Tesseract / LLM Vision распознают скан и закэшируют результат."
)

_SearchMode = Literal["hit", "empty"]


def h_document_id(key: str) -> str:
    return str(uuid5(_H_ID_NS, f"document:{key}"))


def h_attachment_id(key: str) -> UUID:
    return uuid5(_H_ID_NS, f"attachment:{key}")


@dataclass(frozen=True, slots=True)
class HDocStub:
    """One synthetic card + body as the stub EDMS would serve it."""

    key: str
    kind: HDocKind
    filename: str
    title: str
    reg_number: str
    correspondent: str
    #: DocxParser-extracted body ("" for empty/corrupt).
    text: str
    mime_type: str = DOCX_MIME

    @property
    def document_id(self) -> str:
        return h_document_id(self.key)

    @property
    def attachment_id(self) -> UUID:
        return h_attachment_id(self.key)


@dataclass(slots=True)
class AgentHToolCallRecord:
    """One stub MCP invocation (name only — no document bodies in logs)."""

    server_name: str
    tool_name: str
    arguments: dict[str, object]


@dataclass(slots=True)
class AgentHStubMcpRegistry:
    """Fail-closed registry over the H document set; never invents live SED traffic."""

    me: dict[str, object]
    docs: tuple[HDocStub, ...]
    search_mode: _SearchMode = "hit"
    calls: list[AgentHToolCallRecord] = field(default_factory=list)

    # -- MCP registry surface -------------------------------------------------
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
            msg = f"agent-h stub has no tool {tool_call.name!r} on {server_name!r}"
            raise ValueError(msg)
        assert_platform_pin_for_call(descriptor, server_name=server_name, allow_unpinned=allow_unpinned)
        self.calls.append(
            AgentHToolCallRecord(
                server_name=server_name,
                tool_name=tool_call.name,
                arguments=dict(tool_call.arguments),
            )
        )
        return self._dispatch(server_name, tool_call.name, tool_call.arguments)

    # -- harness helpers ------------------------------------------------------
    def tool_names_called(self) -> tuple[str, ...]:
        return tuple(record.tool_name for record in self.calls)

    def reset_calls(self) -> None:
        self.calls.clear()

    def doc_for_attachment(self, attachment_id: str) -> HDocStub | None:
        try:
            wanted = UUID(attachment_id)
        except ValueError:
            return None
        return next((doc for doc in self.docs if doc.attachment_id == wanted), None)

    # -- descriptors ----------------------------------------------------------
    def _descriptors(self, server_name: str) -> dict[str, MCPToolDescriptor]:
        if server_name == "edms":
            return {
                "get_current_user": MCPToolDescriptor(
                    name="get_current_user",
                    description=(
                        "Return the current SED user card (synthetic identity for the eval). "
                        "firstName lastName middleName displayName."
                    ),
                    input_schema=dict(EDMS_GET_CURRENT_USER_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "search_documents": MCPToolDescriptor(
                    name="search_documents",
                    description=(
                        "Search SED documents by free text, correspondent name, registration "
                        "number or category. Returns document hits with document_id, title, "
                        "reg_number and correspondent."
                    ),
                    input_schema=dict(EDMS_SEARCH_DOCUMENTS_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "get_document": MCPToolDescriptor(
                    name="get_document",
                    description=(
                        "Load one SED document card by exact document_id from a prior search. "
                        "Returns title, status, correspondent and an attachments summary."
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
                        "Read an uploaded attachment by attachment_id. Returns fenced extracted "
                        "text, or an extract status plus notice when the body could not be read."
                    ),
                    input_schema=dict(PLATFORM_READ_ATTACHMENT_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
            }
        return {}

    # -- dispatch -------------------------------------------------------------
    def _dispatch(self, server_name: str, tool_name: str, arguments: dict[str, object]) -> MCPToolResult:
        if server_name == "edms" and tool_name == "get_current_user":
            return _json_result({"stub": True, "tool": tool_name, "_synthetic": True, "user": dict(self.me)})
        if server_name == "edms" and tool_name == "search_documents":
            return _json_result(self._search(arguments))
        if server_name == "edms" and tool_name == "get_document":
            return _json_result(self._get_document(arguments))
        if server_name == "platform" and tool_name == "read_attachment":
            return self._read_attachment(arguments)
        msg = f"unhandled stub tool {server_name}.{tool_name}"
        raise ValueError(msg)

    def _search(self, arguments: dict[str, object]) -> dict[str, object]:
        query = str(arguments.get("query") or "")
        if self.search_mode == "empty":
            return {
                "stub": True,
                "tool": "search_documents",
                "_synthetic": True,
                "query": query,
                "total": 0,
                "hits": [],
                "page": 0,
            }
        hits = [
            {
                "document_id": doc.document_id,
                "title": doc.title,
                "reg_number": doc.reg_number,
                "correspondent": {"name": doc.correspondent} if doc.correspondent else None,
                "status": "REGISTERED",
            }
            for doc in self.docs
        ]
        return {
            "stub": True,
            "tool": "search_documents",
            "_synthetic": True,
            "query": query,
            "total": len(hits),
            "hits": hits,
            "page": 0,
        }

    def _get_document(self, arguments: dict[str, object]) -> dict[str, object]:
        doc_id = str(arguments.get("document_id") or "").strip()
        doc = next((item for item in self.docs if item.document_id == doc_id), None)
        if doc is None:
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
            "document_id": doc.document_id,
            "document": {
                "document_id": doc.document_id,
                "title": doc.title,
                "status": "REGISTERED",
                "category": "CONTRACT" if doc.kind == "contract" else "OTHER",
                "reg_number": doc.reg_number,
                "correspondent": {"id": f"corr-{doc.key}", "name": doc.correspondent} if doc.correspondent else None,
            },
            "attachments_summary": {
                "count": 1,
                "items": [{"attachment_id": str(doc.attachment_id), "name": doc.filename}],
                "truncated": False,
            },
            "next_steps": ["list_document_attachments", "download_document_attachment"],
        }

    def _read_attachment(self, arguments: dict[str, object]) -> MCPToolResult:
        raw_id = str(arguments.get("attachment_id") or "").strip()
        doc = self.doc_for_attachment(raw_id) if raw_id else None
        if doc is None:
            # Mirror the platform handler: unusable/unknown -> MCP error result, not a body.
            return MCPToolResult(
                content=[{"type": "text", "text": json.dumps({"error": "attachment not found"}, ensure_ascii=False)}],
                is_error=True,
            )
        if doc.kind == "corrupt":
            return MCPToolResult(
                content=[
                    {
                        "type": "text",
                        "text": json.dumps({"error": "attachment not usable (state=failed)"}, ensure_ascii=False),
                    }
                ],
                is_error=True,
            )
        if not doc.text.strip():
            notice = _EMPTY_NOTICE
            fenced = wrap_untrusted_tool_output(
                notice,
                source=f"attachment:{doc.attachment_id}:{doc.filename}",
            )
            return _json_result(
                {
                    "tool": "read_attachment",
                    "attachment_id": str(doc.attachment_id),
                    "filename": doc.filename,
                    "mime_type": doc.mime_type,
                    "truncated": False,
                    "offset": 0,
                    "total_chars": 0,
                    "ocr_applied": True,
                    "ocr_cached": False,
                    "ocr_engine": None,
                    "extract_status": "empty",
                    "notice": notice,
                    "fenced_text": fenced,
                }
            )
        fenced = wrap_untrusted_tool_output(
            doc.text,
            source=f"attachment:{doc.attachment_id}:{doc.filename}",
        )
        return _json_result(
            {
                "tool": "read_attachment",
                "attachment_id": str(doc.attachment_id),
                "filename": doc.filename,
                "mime_type": doc.mime_type,
                "truncated": False,
                "offset": 0,
                "total_chars": len(doc.text),
                "ocr_applied": False,
                "ocr_cached": False,
                "ocr_engine": None,
                "extract_status": "ok",
                "notice": None,
                "fenced_text": fenced,
            }
        )


def _json_result(payload: Mapping[str, object]) -> MCPToolResult:
    return MCPToolResult(content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}])


def missing_text_notice(attachment_id: UUID) -> str:
    return _MISSING_TEXT_NOTICE.format(attachment_id=attachment_id)


def h_stub_docs(
    parsed: Mapping[str, str],
    *,
    docs: Mapping[str, HDocSpec] | None = None,
) -> tuple[HDocStub, ...]:
    """Build the card set for a case from ``{doc_key: parsed_text}``.

    ``docs`` selects the suite's spec table (dev H1–H20 by default, test H21–H40 when the
    runner passes its suite); the stub never invents a card the suite did not declare.
    """
    from palatium_ai.domain.mcp.agent_h_eval import AGENT_H_DOCS

    spec_by_key: Mapping[str, HDocSpec] = docs if docs is not None else AGENT_H_DOCS

    stubs: list[HDocStub] = []
    for key, text in parsed.items():
        spec = spec_by_key[key]
        stubs.append(
            HDocStub(
                key=key,
                kind=spec.kind,
                filename=spec.filename,
                title=spec.title,
                reg_number=spec.reg_number,
                correspondent=spec.correspondent,
                text=text,
            )
        )
    return tuple(stubs)


def attachment_ids_for(docs: Sequence[HDocStub]) -> list[UUID]:
    return [doc.attachment_id for doc in docs]


__all__ = [
    "DOCX_MIME",
    "AgentHStubMcpRegistry",
    "AgentHToolCallRecord",
    "HDocStub",
    "attachment_ids_for",
    "h_attachment_id",
    "h_document_id",
    "h_stub_docs",
    "missing_text_notice",
]
