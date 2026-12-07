"""Researcher re-reads a thread file with deterministically resolved arguments (070, 020).

The model never chooses the file: ``attachment_id`` comes from the resolver, and a
failure to resolve is a typed refusal instead of a tool call with an invented id.
"""

from __future__ import annotations

import json

from uuid import uuid4

import pytest

from palatium_ai.application.agents.evals.cassette import (
    _packet_from_raw,
    _ResearcherEvalMcpRegistry,
)
from palatium_ai.application.agents.evals.static_llm import SequentialStaticLLMPort
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.researcher import RESEARCHER_CONFIG, ResearcherAgent
from palatium_ai.application.orchestration.agent_bridge import researcher_to_agent_input
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ATTACHMENT_REFERENCE_UNRESOLVED, ResearcherInput, ResearcherOutput
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult
from palatium_ai.domain.mcp.platform_schemas import PLATFORM_READ_ATTACHMENT_SCHEMA
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.file_reference import (
    FileRefCandidate,
    FileReferencePolicy,
    FileReferenceResolution,
)

_SYNTHESIS = json.dumps(
    {
        "summary": "Файл перечитан: структура и требования приведены ниже.",
        "confidence": 0.88,
        "sources_used": ["mcp:platform.read_attachment"],
    },
    ensure_ascii=False,
)
_FILE_TEXT = "Раздел 1. Требования к системе. Срок внедрения — 2025 год."
_ATTACHMENT_ID = uuid4()


class _ReadRegistry(_ResearcherEvalMcpRegistry):
    """Eval registry with the pinned Host-local ``read_attachment`` tool exposed."""

    def __init__(self) -> None:
        super().__init__()
        self._tools["platform"].append(
            MCPToolDescriptor(
                name="read_attachment",
                description="Read the extracted text of an owner-scoped attachment.",
                input_schema=PLATFORM_READ_ATTACHMENT_SCHEMA,
                annotations={"readOnlyHint": True},
            ),
        )

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        self.calls.append((server_name, tool_call))
        attachment_id = str(tool_call.arguments.get("attachment_id", _ATTACHMENT_ID))
        return MCPToolResult(
            content=[
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "tool": "read_attachment",
                            "attachment_id": attachment_id,
                            "fenced_text": wrap_untrusted_tool_output(
                                f"{_FILE_TEXT} [{attachment_id[:8]}]",
                                source=f"attachment:{attachment_id}",
                            ),
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            is_error=False,
        )


class _FakeResolver:
    def __init__(self, resolution: FileReferenceResolution) -> None:
        self._resolution = resolution
        self.calls: list[dict[str, str]] = []

    async def resolve(self, **kwargs: str) -> FileReferenceResolution:
        self.calls.append({key: str(value) for key, value in kwargs.items()})
        return self._resolution


def _resolved() -> FileReferenceResolution:
    return FileReferencePolicy.resolve(
        [FileRefCandidate(attachment_id=_ATTACHMENT_ID, filename="СФУТ 9.03-2025.pdf")],
        hint_text="а из БД взять этот файл и ещё раз прочитать",
    )


def _refused() -> FileReferenceResolution:
    return FileReferencePolicy.resolve([], hint_text="а из БД взять этот файл и ещё раз прочитать")


def _packet(task_id: str):
    return _packet_from_raw(
        {
            "user_text": "а из БД взять этот файл и ещё раз прочитать",
            "task_kind": "knowledge_request",
            "route": "researcher",
            "requires_mcp": True,
            "requires_tool_call": True,
            "selected_strategy": "direct_tool_call",
            "server_name": "platform",
            "tool_name": "read_attachment",
            "route_plan": "thread file re-read from storage",
        },
        task_id,
    )


async def _run(
    resolver: _FakeResolver | None,
    *,
    packet: object | None = None,
) -> tuple[AgentOutput, SequentialStaticLLMPort, _ReadRegistry]:
    task_id = str(uuid4())
    llm = SequentialStaticLLMPort([_SYNTHESIS])
    registry = _ReadRegistry()
    harness = Harness(llm=llm)
    agent = ResearcherAgent(
        harness,
        RESEARCHER_CONFIG,
        llm,
        mcp_registry=registry,
        file_reference_resolver=resolver,  # type: ignore[arg-type]  # duck-typed fake (017)
    )
    output = await harness.execute_with_guardrails(
        agent,
        researcher_to_agent_input(
            ResearcherInput(
                task_id=task_id,
                context_packet=packet if packet is not None else _packet(task_id),  # type: ignore[arg-type]  # test double (017)
            ),
            trace_id="file-reread",
            thread_id="thread-reread",
            user_id="actor-user",
        ),
    )
    return output, llm, registry


@pytest.mark.asyncio()
async def test_resolved_reference_reads_the_file_then_synthesizes() -> None:
    """Analysis re-read: deterministic args, then one synthesis — never a body dump."""
    output, llm, registry = await _run(_FakeResolver(_resolved()))

    assert output.status == "success"
    assert isinstance(output.output, ResearcherOutput)
    assert registry.calls, "read_attachment must be invoked"
    server_name, call = registry.calls[0]
    assert (server_name, call.name) == ("platform", "read_attachment")
    assert call.arguments["attachment_id"] == str(_ATTACHMENT_ID)
    # Actor identity is bound from the agent context, never authored by the model (020).
    assert call.arguments["user_id"] == "actor-user"
    # Non-verbatim ask: one synthesis call over the body, then the budgeted extractive
    # map pass (P0 evidence repair) that tries to acquire verbatim quotes when the
    # synthesis mints no findings (055).
    assert len(llm.calls) == 2
    assert "UNTRUSTED_TOOL_OUTPUT" not in output.output.summary
    assert "read_attachment" not in output.output.summary
    assert "Требования к системе" not in output.output.summary


@pytest.mark.asyncio()
async def test_verbatim_reference_seals_the_body_without_synthesis() -> None:
    """Extract / OCR ask keeps the deterministic seal — no synthesis LLM (W10.2)."""
    from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

    packet = _packet_from_raw(
        {
            "user_text": "дай полный текст файла из этого чата",
            "task_kind": "knowledge_request",
            "route": "researcher",
            "requires_mcp": True,
            "requires_tool_call": True,
            "selected_strategy": "direct_tool_call",
            "server_name": "platform",
            "tool_name": "read_attachment",
            "route_plan": "thread file re-read from storage",
            "candidate_capabilities": [VERBATIM_EXTRACTION_CAPABILITY],
        },
        "verbatim-task",
    )
    output, llm, registry = await _run(_FakeResolver(_resolved()), packet=packet)

    assert registry.calls, "read_attachment must be invoked"
    assert output.status == "success"
    assert isinstance(output.output, ResearcherOutput)
    assert llm.calls == []
    assert "Требования к системе" in output.output.summary
    assert "read_attachment" not in output.output.summary


@pytest.mark.asyncio()
async def test_unresolved_reference_refuses_instead_of_guessing() -> None:
    output, llm, registry = await _run(_FakeResolver(_refused()))

    assert registry.calls == []
    assert output.status == "failure"
    assert output.error_message == ATTACHMENT_REFERENCE_UNRESOLVED
    assert isinstance(output.output, ResearcherOutput)
    assert "загруженных файлов" in output.output.summary
    assert llm.calls == []


@pytest.mark.asyncio()
async def test_missing_resolver_fails_closed_without_a_tool_call() -> None:
    output, _, registry = await _run(None)

    assert registry.calls == []
    assert output.status == "failure"
    assert output.error_message == ATTACHMENT_REFERENCE_UNRESOLVED
    assert isinstance(output.output, ResearcherOutput)
    from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy

    assert InternalVocabularyPolicy.find_terms(output.output.summary) == ()


@pytest.mark.asyncio()
async def test_file_hint_never_contains_assistant_prose_or_memory_hints() -> None:
    """Regression: the previous answer's «обращение» must not leak into file resolution.

    Assistant text and extracted facts are not evidence of which file the user
    meant — they made a bare word resolve an unrelated thread file (055).
    """
    task_id = str(uuid4())
    llm = SequentialStaticLLMPort([_SYNTHESIS])
    registry = _ReadRegistry()
    harness = Harness(llm=llm)
    resolver = _FakeResolver(_refused())
    agent = ResearcherAgent(
        harness,
        RESEARCHER_CONFIG,
        llm,
        mcp_registry=registry,
        file_reference_resolver=resolver,  # type: ignore[arg-type]  # duck-typed fake (017)
    )

    await harness.execute_with_guardrails(
        agent,
        researcher_to_agent_input(
            ResearcherInput(
                task_id=task_id,
                context_packet=_packet(task_id),
                prior_context="В ответ на Ваше обращение сообщаем следующее: документ принят.",
                memory_hints=("Пользователь прикладывал Обращение.docx",),
            ),
            trace_id="file-reread",
            thread_id="thread-reread",
            user_id="actor-user",
        ),
    )

    assert resolver.calls, "resolver must be consulted before the tool call"
    hint = resolver.calls[0]["hint_text"]
    assert hint == "а из БД взять этот файл и ещё раз прочитать"
    assert "обращение" not in hint.casefold()


@pytest.mark.asyncio()
async def test_refusal_text_never_names_internal_context_fields() -> None:
    output, _, _ = await _run(_FakeResolver(_refused()))

    assert isinstance(output.output, ResearcherOutput)
    summary = output.output.summary
    for leaked in ("attachment_context", "prior_context", "memory_hints", "context_packet"):
        assert leaked not in summary


def _plural_resolution() -> FileReferenceResolution:
    return FileReferencePolicy.resolve_all(
        [
            FileRefCandidate(attachment_id=uuid4(), filename="Договор.pdf"),
            FileRefCandidate(attachment_id=uuid4(), filename="Приложение.docx"),
        ]
    )


def _plural_packet(task_id: str):
    """Thread re-read whose plurality Intent already resolved (scope="all")."""
    return _packet(task_id).model_copy(
        update={
            "user_text": "сравни оба файла из этого чата",
            "attachment_scope": "all",
        }
    )


@pytest.mark.asyncio()
async def test_plural_ask_reads_every_file_then_synthesizes_once() -> None:
    """«Сравни оба файла» = N reads + one answer, not one read and a guess."""
    task_id = str(uuid4())
    resolution = _plural_resolution()
    resolver = _FakeResolver(resolution)

    output, llm, registry = await _run(resolver, packet=_plural_packet(task_id))

    assert output.status == "success"
    assert resolver.calls[0]["all_requested"] == "True"
    read_ids = [call.arguments["attachment_id"] for _server, call in registry.calls]
    assert read_ids == [str(item) for item in resolution.attachment_ids]
    assert len(read_ids) == 2
    # Each file gets a slice of ONE document budget so the merged evidence still fits
    # the synthesis prompt (065) instead of dropping the second file silently.
    # P2 plural pool: 24k shared across both reads (12k each), not the singular 12k cap.
    for _server, call in registry.calls:
        assert call.arguments["max_chars"] == str(24_000 // 2)
    # One synthesis, then the budgeted extractive map pass (P0 evidence repair).
    assert len(llm.calls) == 2


@pytest.mark.asyncio()
async def test_plural_ask_with_one_file_falls_back_to_the_single_read_path() -> None:
    task_id = str(uuid4())
    single = FileReferencePolicy.resolve_all([FileRefCandidate(attachment_id=_ATTACHMENT_ID, filename="Договор.pdf")])
    resolver = _FakeResolver(single)

    output, _, registry = await _run(resolver, packet=_plural_packet(task_id))

    assert output.status == "success"
    assert len(registry.calls) == 1
    assert registry.calls[0][1].arguments["attachment_id"] == str(_ATTACHMENT_ID)
