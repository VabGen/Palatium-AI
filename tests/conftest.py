# tests/conftest.py

# ruff: noqa: E402 — env defaults MUST be set before the palatium_ai imports below
# (Settings() reads os.environ at import time; see the block after `import os`).

"""Общие фикстуры для тестов."""

from __future__ import annotations

# ────────────────────────────────────────────────────────────────────────────
# Test env defaults — MUST run before any palatium_ai import.
# Settings() uses pydantic-settings and pulls POSTGRES_* in DatabaseConfig,
# which has no defaults for user/password/db. In CI env/.env is absent,
# so without these defaults test collection itself blows up.
# ────────────────────────────────────────────────────────────────────────────
import os
import re
import tempfile

from pathlib import Path

_TEST_ENV_DEFAULTS = {
    "POSTGRES_USER": "postgres",
    "POSTGRES_PASSWORD": "test",
    "POSTGRES_DB": "postgres",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "POSTGRES_SCHEMA": "palatium_ai",
    "LITELLM_MASTER_KEY": "sk-test",
    "PALATIUM_GATEWAY_URL": "http://localhost:4000",
    # .env.example defaults to openai without keys; unit tests must not require cloud creds.
    "LLM_DEFAULT_PROVIDER": "gateway",
    "EMBEDDING_DEFAULT_PROVIDER": "ollama",
    "MEMORY_EMBEDDING_PROVIDER": "ollama",
    "KNOWLEDGE_EMBEDDING_PROVIDER": "ollama",
}

_env_example = Path(__file__).resolve().parent.parent / "env" / ".env.example"
if _env_example.exists():
    # Parse with python-dotenv — the same parser pydantic-settings uses for
    # env/.env. Naive ``split("=")`` kept inline comments after quoted values
    # (`KEY="x"  # comment`), so tests asserted on host-specific garbage instead
    # of the documented defaults.
    from dotenv import dotenv_values

    for _key, _value in dotenv_values(_env_example).items():
        if _key and _value is not None:
            os.environ.setdefault(_key, _value)

for _key, _value in _TEST_ENV_DEFAULTS.items():
    os.environ[_key] = _value

# ────────────────────────────────────────────────────────────────────────────
# Audit chain: tests must never append to the operational trail.
#
# The chain is append-only and tamper-evident: a fabricated `hitl_card_created` or
# `attachment_init` written by a test cannot be removed without cutting the chain, so it
# must not be written at all. Without this, `get_audit_logger()` resolved to
# `.cursor/logs/audit-chain.log` and one unit run left hundreds of fake approvals in the
# security log (040). A throwaway path per test process keeps tamper evidence honest;
# the real format is covered by `tests/unit/test_audit_chain_hook_parity.py`.
_TEST_AUDIT_LOG = Path(tempfile.gettempdir()) / "palatium-tests" / str(os.getpid()) / "audit-chain.log"
os.environ["AUDIT_LOG_FILE"] = str(_TEST_AUDIT_LOG)
# ────────────────────────────────────────────────────────────────────────────
# ────────────────────────────────────────────────────────────────────────────

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio

from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.llm.models import (
    ChatMessage,
    LLMCompletion,
    LLMResponseFormat,
    LLMStreamDelta,
)
from palatium_ai.domain.mcp.edms_lexicon import (
    ARCHIVE_DOCUMENT_LEXICON,
    ATTACH_DOCUMENT_FILE_LEXICON,
    BPMN_START_AFTER_LEXICON,
    BPMN_START_BEFORE_LEXICON,
    CREATE_CORRESPONDENT_LEXICON,
    CREATE_DOCUMENT_LEXICON,
    DOWNLOAD_DOCUMENT_ATTACHMENT_LEXICON,
    FREE_REGISTER_DOCUMENT_LEXICON,
    GET_CURRENT_USER_LEXICON,
    GET_DIRECTORY_ITEM_LEXICON,
    GET_DOCUMENT_LEXICON,
    GET_DOCUMENT_PROCESS_SUMMARY_LEXICON,
    GET_EMPLOYEE_LEXICON,
    GET_MY_QUEUE_COUNTS_LEXICON,
    GET_MY_WORK_STATS_LEXICON,
    GET_SAVED_SEARCH_FILTER_LEXICON,
    GET_TASK_LEXICON,
    LIST_CUSTOM_VIEWS_LEXICON,
    LIST_DEPARTMENT_EMPLOYEES_LEXICON,
    LIST_DIRECTORIES_LEXICON,
    LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_LEXICON,
    LIST_DOCUMENT_ATTACHMENTS_LEXICON,
    LIST_DOCUMENT_COMMENTS_LEXICON,
    LIST_DOCUMENT_FACETS_LEXICON,
    LIST_DOCUMENT_INTRODUCTIONS_LEXICON,
    LIST_DOCUMENT_RECIPIENTS_LEXICON,
    LIST_DOCUMENT_TASKS_LEXICON,
    LIST_RECENT_DOCUMENTS_LEXICON,
    LIST_RELATED_DOCUMENTS_LEXICON,
    LIST_SAVED_SEARCH_FILTERS_LEXICON,
    REGISTER_DOCUMENT_LEXICON,
    SEARCH_DIRECTORY_LEXICON,
    SEARCH_DOCUMENTS_LEXICON,
    SEARCH_EMPLOYEES_LEXICON,
    SEARCH_TASKS_LEXICON,
)
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
    EDMS_BPMN_START_AFTER_SCHEMA,
    EDMS_BPMN_START_BEFORE_SCHEMA,
    EDMS_CREATE_CORRESPONDENT_SCHEMA,
    EDMS_CREATE_DOCUMENT_SCHEMA,
    EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA,
    EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
    EDMS_GET_CURRENT_USER_SCHEMA,
    EDMS_GET_DIRECTORY_ITEM_SCHEMA,
    EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA,
    EDMS_GET_DOCUMENT_SCHEMA,
    EDMS_GET_EMPLOYEE_SCHEMA,
    EDMS_GET_MY_QUEUE_COUNTS_SCHEMA,
    EDMS_GET_MY_WORK_STATS_SCHEMA,
    EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA,
    EDMS_GET_TASK_SCHEMA,
    EDMS_LIST_CUSTOM_VIEWS_SCHEMA,
    EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA,
    EDMS_LIST_DIRECTORIES_SCHEMA,
    EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_FACETS_SCHEMA,
    EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA,
    EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_TASKS_SCHEMA,
    EDMS_LIST_RECENT_DOCUMENTS_SCHEMA,
    EDMS_LIST_RELATED_DOCUMENTS_SCHEMA,
    EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA,
    EDMS_REGISTER_DOCUMENT_SCHEMA,
    EDMS_SEARCH_DIRECTORY_SCHEMA,
    EDMS_SEARCH_DOCUMENTS_SCHEMA,
    EDMS_SEARCH_EMPLOYEES_SCHEMA,
    EDMS_SEARCH_TASKS_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary
from palatium_ai.domain.memory.replay import ReplayPlan, plan_turn_replay
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

if TYPE_CHECKING:
    from palatium_ai.application.agents.analyst import AnalystAgent
    from palatium_ai.application.agents.coder import CoderAgent
    from palatium_ai.application.agents.context_enricher import ContextualizerAgent, ContextWeaverAgent
    from palatium_ai.application.agents.critic import CriticAgent
    from palatium_ai.application.agents.formatter import FormatterAgent
    from palatium_ai.application.agents.researcher import ResearcherAgent
    from palatium_ai.application.agents.supervisor import SupervisorAgent


class PlatformKnowledgeMcpRegistry:
    """Minimal MCPRegistryPort for in-process platform tools."""

    def __init__(self, handler: object) -> None:
        self._handler = handler

    def list_servers(self) -> list[str]:
        return ["platform"]

    async def list_tools(self, server_name: str) -> list[MCPToolDescriptor]:
        _ = server_name
        return []

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        _ = server_name
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        _ = server_name, tool_name
        return None

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        if server_name != "platform":
            msg = f"unexpected MCP server: {server_name}"
            raise ValueError(msg)
        return await self._handler.call_tool(tool_call.name, tool_call.arguments)  # type: ignore[union-attr]


def make_platform_mcp_registry(
    *,
    memory_port: object | None = None,
    knowledge_port: object | None = None,
    consolidation: object | None = None,
    skill_catalog: object | None = None,
    skills_self_authored_enabled: bool = False,
    code_runner: object | None = None,
    code_attachment_stager: object | None = None,
) -> PlatformKnowledgeMcpRegistry:
    from palatium_ai.infrastructure.knowledge.in_memory_knowledge_port import InMemoryKnowledgePort
    from palatium_ai.infrastructure.mcp.platform_tool_handler import PlatformToolHandler
    from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

    handler = PlatformToolHandler(
        knowledge_port=knowledge_port or InMemoryKnowledgePort(),  # type: ignore[arg-type]
        memory_port=memory_port or InMemoryMemoryPort(),  # type: ignore[arg-type]
        consolidation=consolidation,  # type: ignore[arg-type]
        skill_catalog=skill_catalog,  # type: ignore[arg-type]
        skills_self_authored_enabled=skills_self_authored_enabled,
        code_runner=code_runner,  # type: ignore[arg-type]
        code_attachment_stager=code_attachment_stager,  # type: ignore[arg-type]
    )
    return PlatformKnowledgeMcpRegistry(handler)


def make_document_ingest_stack(
    knowledge_port: object | None = None,
) -> tuple[object, object, object, object]:
    """DocumentIngestService + HitlService + KnowledgePort + PlatformToolHandler."""
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.text_ingestor import TEXT_INGESTOR_CONFIG, TextIngestorAgent
    from palatium_ai.application.services.document_ingest_service import DocumentIngestService
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
    from palatium_ai.infrastructure.knowledge.in_memory_knowledge_port import InMemoryKnowledgePort
    from palatium_ai.infrastructure.mcp.platform_tool_handler import PlatformToolHandler

    resolved_knowledge = knowledge_port or InMemoryKnowledgePort()
    handler = PlatformToolHandler(knowledge_port=resolved_knowledge)  # type: ignore[arg-type]
    harness = Harness(llm=FakeLLMPort('{"prefixes": ["Intro section about onboarding.", "Security section about passwords."]}'))
    hitl = HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!")
    ingest = DocumentIngestService(
        harness=harness,
        text_ingestor=TextIngestorAgent(harness, TEXT_INGESTOR_CONFIG),
        hitl_service=hitl,
        mcp_registry=PlatformKnowledgeMcpRegistry(handler),
    )
    return ingest, resolved_knowledge, hitl, handler


def make_memory_hitl_stack() -> tuple[object, object, object, object, object]:
    """MemorySaveService + MemoryForgetService + HitlService + MemoryPort + handler."""
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.application.services.memory_forget_service import MemoryForgetService
    from palatium_ai.application.services.memory_save_service import MemorySaveService
    from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
    from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
    from palatium_ai.infrastructure.knowledge.in_memory_knowledge_port import InMemoryKnowledgePort
    from palatium_ai.infrastructure.mcp.platform_tool_handler import PlatformToolHandler
    from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

    port = InMemoryMemoryPort()
    handler = PlatformToolHandler(knowledge_port=InMemoryKnowledgePort(), memory_port=port)
    registry = PlatformKnowledgeMcpRegistry(handler)
    hitl = HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!")
    save = MemorySaveService(
        hitl_service=hitl,
        mcp_registry=registry,
        scratchpad=SessionScratchpadService(port),
    )
    forget = MemoryForgetService(
        hitl_service=hitl,
        mcp_registry=registry,
        memory_port=port,
        scratchpad=SessionScratchpadService(port),
    )
    return save, forget, port, hitl, handler


def make_memory_consolidate_hitl_stack(
    *,
    llm_content: str,
    dialog_turns: list[tuple[str, str]] | None = None,
) -> tuple[object, object, object, object, object, object]:
    """MemoryConsolidateService + consolidation worker + HITL + port + handler + dialog."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.application.services.memory_consolidate_service import MemoryConsolidateService
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.application.services.memory_fact_persistence import MemoryFactPersistenceService
    from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
    from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
    from palatium_ai.infrastructure.knowledge.in_memory_knowledge_port import InMemoryKnowledgePort
    from palatium_ai.infrastructure.mcp.platform_tool_handler import PlatformToolHandler
    from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

    class _DialogStore:
        def __init__(self, turns: list[tuple[str, str]]) -> None:
            self._turns = turns

        async def append_turn(self, **_kwargs: object) -> DialogTurn:
            raise NotImplementedError

        async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
            items = tuple(
                DialogTurn(
                    id=uuid4(),
                    thread_id=thread_id,
                    role=role,  # type: ignore[arg-type]
                    content=content,
                    seq=idx,
                    created_at=datetime.now(UTC),
                )
                for idx, (role, content) in enumerate(self._turns[:limit])
            )
            return DialogTurnWindow(thread_id=thread_id, turns=items, limit=limit)

    port = InMemoryMemoryPort()
    handler = PlatformToolHandler(knowledge_port=InMemoryKnowledgePort(), memory_port=port)
    registry = PlatformKnowledgeMcpRegistry(handler)
    harness = Harness(llm=FakeLLMPort(llm_content))
    keeper = MemoryKeeperAgent(harness, MEMORY_KEEPER_CONFIG)
    dialog = _DialogStore(
        dialog_turns
        or [
            ("user", "Составь план встречи"),
            ("assistant", "1. Цель 2. Повестка"),
            ("user", "Дай в виде таблицы"),
        ]
    )
    from palatium_ai.infrastructure.memory.extract_job_queue import InMemoryExtractJobQueue

    consolidation = MemoryExtractService(
        harness=harness,
        memory_keeper=keeper,
        memory_port=port,
        memory_persistence=MemoryFactPersistenceService(registry),
        job_queue=InMemoryExtractJobQueue(),
        dialog_turn_store=dialog,  # type: ignore[arg-type]
        poll_seconds=0.05,
    )
    handler._consolidation = consolidation  # late-bind for MCP extract_transcript_memories
    hitl = HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!")
    consolidate = MemoryConsolidateService(hitl_service=hitl, mcp_registry=registry)
    return consolidate, consolidation, port, hitl, handler, dialog


class FakeLLMPort:
    """In-memory LLMPort для unit-тестов."""

    def __init__(self, content: str, *, model: str = "test-model") -> None:
        self._content = content
        self._model = model
        self.calls: list[list[ChatMessage]] = []
        self.last_kwargs: dict[str, object] = {}

    @property
    def resolved_model(self) -> str:
        """Model this fake reports — harness logs it, tests assert on it."""
        return self._model

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        response_schema: object = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> LLMCompletion:
        self.last_kwargs = {
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": response_format,
            "response_model": response_model,
            "response_schema": response_schema,
            "timeout_seconds": timeout_seconds,
            "reasoning_effort": reasoning_effort,
            "verbosity": verbosity,
        }
        self.calls.append(messages)
        return LLMCompletion(content=self._content, model=model or self._model)

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        response_schema: object = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        await self.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        yield LLMStreamDelta(content=self._content)


class SequentialFakeLLMPort:
    """LLMPort, который отдаёт ответы по очереди."""

    def __init__(self, responses: list[str], *, model: str = "test-model") -> None:
        self._responses = responses
        self._model = model
        self.calls: list[list[ChatMessage]] = []
        self._index = 0

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        response_schema: object = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> LLMCompletion:
        _ = temperature, max_tokens, response_format, response_model, response_schema, timeout_seconds
        _ = reasoning_effort, verbosity
        self.calls.append(messages)
        if self._index >= len(self._responses):
            raise RuntimeError("SequentialFakeLLMPort has no more responses")
        content = self._responses[self._index]
        self._index += 1
        return LLMCompletion(content=content, model=model or self._model)

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        response_schema: object = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        completion = await self.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            timeout_seconds=timeout_seconds,
            response_model=response_model,
            response_schema=response_schema,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        yield LLMStreamDelta(content=completion.content)


class ReplayClaimant:
    """``claim_turn_replay`` для in-memory хранилищ (шаг 1.8, owner).

    Исполняет ровно то, что делает Postgres-хранилище: план по ``plan_turn_replay``,
    удаление **по id** и одна вставка user-реплики повтора. Фейку нужен только свой
    ``_turns`` и ``append_turn`` — сама заявка не переписывается в каждом тесте заново,
    иначе фейки расходятся с портом (так ``claim_turn_replay`` и оказался пропущен в
    четырёх интеграционных хранилищах).
    """

    _turns: dict[str, list[DialogTurn]]

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        task_id: str | None = None,
        payload: object | None = None,
    ) -> DialogTurn:  # pragma: no cover - реализация есть в каждом наследнике
        raise NotImplementedError

    async def claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, object] | None = None,
    ) -> ReplayPlan:
        """Mirror the Postgres claim: plan on the real turns, delete by id, one append."""
        turns = tuple(self._turns.get(thread_id, []))
        plan = plan_turn_replay(turns, task_id=task_id)
        doomed = set(plan.delete_ids)
        if doomed:
            self._turns[thread_id] = [turn for turn in turns if turn.id not in doomed]
        if plan.append_user:
            await self.append_turn(thread_id=thread_id, role="user", content=content, task_id=task_id, payload=payload)
        return plan


class FakeDialogTurnStore(ReplayClaimant):
    """In-memory dialog turns for integration/follow-up tests."""

    def __init__(self) -> None:
        self._turns: dict[str, list[DialogTurn]] = {}

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        task_id: str | None = None,
        payload: object | None = None,
    ) -> DialogTurn:
        _ = payload
        seq = len(self._turns.get(thread_id, []))
        turn = DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role=role,  # type: ignore[arg-type]
            content=content,
            task_id=task_id,
            seq=seq,
            created_at=datetime.now(UTC),
        )
        self._turns.setdefault(thread_id, []).append(turn)
        return turn

    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        items = self._turns.get(thread_id, [])[-limit:]
        return DialogTurnWindow(thread_id=thread_id, turns=tuple(items), limit=limit)

    async def truncate_keeping(self, *, thread_id: str, keep: int) -> int:
        items = self._turns.get(thread_id, [])
        safe_keep = max(0, keep)
        if safe_keep >= len(items):
            return 0
        deleted = len(items) - safe_keep
        self._turns[thread_id] = items[:safe_keep]
        return deleted


class FakeMCPRegistry:
    """In-memory MCP registry for unit-tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, MCPToolCall]] = []
        self._tools = {
            "edms": [
                MCPToolDescriptor(
                    name="get_current_user",
                    description=(f"Return the authenticated SED employee (roles, department). {GET_CURRENT_USER_LEXICON}"),
                    input_schema=EDMS_GET_CURRENT_USER_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="search_documents",
                    description=(f"Search EDMS documents by query string. {SEARCH_DOCUMENTS_LEXICON}"),
                    input_schema=EDMS_SEARCH_DOCUMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_document",
                    description=(f"Fetch one EDMS document card by exact document_id. {GET_DOCUMENT_LEXICON}"),
                    input_schema=EDMS_GET_DOCUMENT_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="search_employees",
                    description=(f"Search SED employees by name fragment. {SEARCH_EMPLOYEES_LEXICON}"),
                    input_schema=EDMS_SEARCH_EMPLOYEES_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_employee",
                    description=(f"Fetch one SED employee card. {GET_EMPLOYEE_LEXICON}"),
                    input_schema=EDMS_GET_EMPLOYEE_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_directories",
                    description=(f"List SED directory catalogs. {LIST_DIRECTORIES_LEXICON}"),
                    input_schema=EDMS_LIST_DIRECTORIES_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="search_directory",
                    description=(f"Search one SED directory catalog. {SEARCH_DIRECTORY_LEXICON}"),
                    input_schema=EDMS_SEARCH_DIRECTORY_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_directory_item",
                    description=(f"Fetch one SED directory entry. {GET_DIRECTORY_ITEM_LEXICON}"),
                    input_schema=EDMS_GET_DIRECTORY_ITEM_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_attachments",
                    description=(f"List attachment metadata for one EDMS document. {LIST_DOCUMENT_ATTACHMENTS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="download_document_attachment",
                    description=(f"Download SED attachment with text/OCR extract. {DOWNLOAD_DOCUMENT_ATTACHMENT_LEXICON}"),
                    input_schema=EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="search_tasks",
                    description=(f"Search SED tasks/поручения. {SEARCH_TASKS_LEXICON}"),
                    input_schema=EDMS_SEARCH_TASKS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_task",
                    description=(f"Fetch one SED task card. {GET_TASK_LEXICON}"),
                    input_schema=EDMS_GET_TASK_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_tasks",
                    description=(f"List tasks on one document. {LIST_DOCUMENT_TASKS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_TASKS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_related_documents",
                    description=(f"List related documents. {LIST_RELATED_DOCUMENTS_LEXICON}"),
                    input_schema=EDMS_LIST_RELATED_DOCUMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_document_process_summary",
                    description=(f"BPMN process summary whitelist. {GET_DOCUMENT_PROCESS_SUMMARY_LEXICON}"),
                    input_schema=EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_facets",
                    description=(f"Document facets analytics. {LIST_DOCUMENT_FACETS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_FACETS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_recent_documents",
                    description=(f"Recent documents. {LIST_RECENT_DOCUMENTS_LEXICON}"),
                    input_schema=EDMS_LIST_RECENT_DOCUMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_saved_search_filters",
                    description=(f"Saved search filters. {LIST_SAVED_SEARCH_FILTERS_LEXICON}"),
                    input_schema=EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_saved_search_filter",
                    description=(f"Get saved search filter. {GET_SAVED_SEARCH_FILTER_LEXICON}"),
                    input_schema=EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_custom_views",
                    description=(f"Custom views. {LIST_CUSTOM_VIEWS_LEXICON}"),
                    input_schema=EDMS_LIST_CUSTOM_VIEWS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_recipients",
                    description=(f"Document recipients. {LIST_DOCUMENT_RECIPIENTS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_introductions",
                    description=(f"Document introductions. {LIST_DOCUMENT_INTRODUCTIONS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_additional_documents",
                    description=(f"Additional documents. {LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_document_comments",
                    description=(f"Document comments. {LIST_DOCUMENT_COMMENTS_LEXICON}"),
                    input_schema=EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="list_department_employees",
                    description=(f"Department employees. {LIST_DEPARTMENT_EMPLOYEES_LEXICON}"),
                    input_schema=EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_my_work_stats",
                    description=(f"My work digest stats. {GET_MY_WORK_STATS_LEXICON}"),
                    input_schema=EDMS_GET_MY_WORK_STATS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="get_my_queue_counts",
                    description=(f"Home queue counters. {GET_MY_QUEUE_COUNTS_LEXICON}"),
                    input_schema=EDMS_GET_MY_QUEUE_COUNTS_SCHEMA,
                    annotations={"readOnlyHint": True},
                ),
                MCPToolDescriptor(
                    name="archive_document",
                    description=(f"Archive one EDMS document by exact document_id. {ARCHIVE_DOCUMENT_LEXICON}"),
                    input_schema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": True},
                ),
                MCPToolDescriptor(
                    name="create_correspondent",
                    description=(f"Create SED correspondent. {CREATE_CORRESPONDENT_LEXICON}"),
                    input_schema=EDMS_CREATE_CORRESPONDENT_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": False},
                ),
                MCPToolDescriptor(
                    name="create_document",
                    description=(f"Create SED draft document. {CREATE_DOCUMENT_LEXICON}"),
                    input_schema=EDMS_CREATE_DOCUMENT_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": False},
                ),
                MCPToolDescriptor(
                    name="attach_document_file",
                    description=(f"Attach file to SED document. {ATTACH_DOCUMENT_FILE_LEXICON}"),
                    input_schema=EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": False},
                ),
                MCPToolDescriptor(
                    name="register_document",
                    description=(f"Register SED document. {REGISTER_DOCUMENT_LEXICON}"),
                    input_schema=EDMS_REGISTER_DOCUMENT_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": True},
                ),
                MCPToolDescriptor(
                    name="free_register_document",
                    description=(f"Free-register SED document. {FREE_REGISTER_DOCUMENT_LEXICON}"),
                    input_schema=EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": True},
                ),
                MCPToolDescriptor(
                    name="bpmn_start_before",
                    description=(f"BPMN start-before process move. {BPMN_START_BEFORE_LEXICON}"),
                    input_schema=EDMS_BPMN_START_BEFORE_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": True},
                ),
                MCPToolDescriptor(
                    name="bpmn_start_after",
                    description=(f"BPMN start-after process move. {BPMN_START_AFTER_LEXICON}"),
                    input_schema=EDMS_BPMN_START_AFTER_SCHEMA,
                    annotations={"readOnlyHint": False, "destructiveHint": True},
                ),
            ]
        }

    def list_servers(self) -> list[str]:
        """Возвращает список серверов."""
        return list(self._tools.keys())

    async def list_tools(self, server_name: str, *, force_refresh: bool = False) -> list[MCPToolDescriptor]:
        """Возвращает tools указанного тестового сервера."""
        _ = force_refresh
        return self._tools[server_name]

    async def list_tool_summaries(self, server_name: str, *, force_refresh: bool = False) -> list[MCPToolSummary]:
        """Progressive disclosure summaries for capability discovery."""
        tools = await self.list_tools(server_name, force_refresh=force_refresh)
        return [tool.to_summary() for tool in tools]

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        """Return one full descriptor by name."""
        tools = await self.list_tools(server_name)
        return next((tool for tool in tools if tool.name == tool_name), None)

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        """Запоминает вызов и возвращает stub content."""
        _ = allow_unpinned
        self.calls.append((server_name, tool_call))
        return MCPToolResult(
            content=[{"type": "text", "text": f"Stub MCP result for {tool_call.arguments.get('query', '')}"}],
            is_error=False,
        )


@pytest.fixture()
def sample_agent_config() -> AgentConfig:
    """AgentConfig с одним разрешённым инструментом."""
    return AgentConfig(
        name="test_worker",
        role="analyst",
        model_tier="small",
        temperature=0.0,
        allowed_tools=("search",),
        timeout_seconds=5,
        max_retries=1,
        confidence_threshold=0.7,
    )


@pytest.fixture(autouse=True, scope="session")
def _reset_settings_cache():
    """Ensure get_settings() reads current env, not a stale cache."""
    from palatium_ai.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture(autouse=True)
async def _close_llm_transport() -> AsyncIterator[None]:
    """Close the loop-scoped LiteLLM HTTP session after every test.

    ``asyncio_default_fixture_loop_scope = function`` means each async test owns a loop;
    a session kept in the module registry would outlive that loop and surface later as
    an "Unclosed client session" warning — which ``filterwarnings = error`` rejects.
    The fixture runs while the test's loop is still alive, so the close can be awaited.
    """
    from palatium_ai.infrastructure.llm.shared_transport import aclose_shared_client_sessions

    yield
    await aclose_shared_client_sessions()


def make_graph_checkpointer():
    """Checkpoint saver with platform serde (tests may import infrastructure)."""
    from langgraph.checkpoint.memory import MemorySaver

    from palatium_ai.infrastructure.memory.checkpoint_serde import build_checkpoint_serde

    return MemorySaver(serde=build_checkpoint_serde())


def make_intent_stack(llm: FakeLLMPort) -> tuple[object, object]:
    """Harness + IntentClassifierAgent for graph/unit tests."""
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent

    harness = Harness(llm=llm)
    return harness, IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)


async def run_contextualizer(llm: FakeLLMPort | SequentialFakeLLMPort, task_input: object):
    """Harness path for Contextualizer unit/eval tests."""
    from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.orchestration.agent_bridge import (
        contextualizer_output_to_task_result,
        contextualizer_to_agent_input,
    )

    harness = Harness(llm=llm)  # type: ignore[arg-type]
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    agent_input = contextualizer_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-eval",
        thread_id=task_input.dialog_window.thread_id,  # type: ignore[union-attr]
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return contextualizer_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


async def run_supervisor(task_input: object):
    """Harness path for Supervisor unit tests."""
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.supervisor import SUPERVISOR_CONFIG, SupervisorAgent
    from palatium_ai.application.orchestration.agent_bridge import (
        supervisor_output_to_task_result,
        supervisor_to_agent_input,
    )

    harness = Harness(llm=FakeLLMPort("{}"))
    agent = SupervisorAgent(harness, SUPERVISOR_CONFIG)
    agent_input = supervisor_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-supervisor",
        thread_id="thread-supervisor",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return supervisor_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


def make_supervisor_agent(harness: object | None = None) -> SupervisorAgent:
    """SupervisorAgent bound to harness (no LLM calls)."""
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.supervisor import SUPERVISOR_CONFIG, SupervisorAgent

    resolved = harness or Harness(llm=FakeLLMPort("{}"))
    return SupervisorAgent(resolved, SUPERVISOR_CONFIG)  # type: ignore[arg-type]


def make_critic_agent(llm: FakeLLMPort | SequentialFakeLLMPort, harness: object | None = None) -> CriticAgent:
    from palatium_ai.application.agents.critic import CRITIC_CONFIG, CriticAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=llm)  # type: ignore[arg-type]
    return CriticAgent(resolved, CRITIC_CONFIG)  # type: ignore[arg-type]


def make_formatter_agent(llm: FakeLLMPort | SequentialFakeLLMPort, harness: object | None = None) -> FormatterAgent:
    from palatium_ai.application.agents.formatter import FORMATTER_CONFIG, FormatterAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=llm)  # type: ignore[arg-type]
    return FormatterAgent(resolved, FORMATTER_CONFIG)  # type: ignore[arg-type]


async def run_critic(task_input: object, llm: FakeLLMPort | SequentialFakeLLMPort):
    from palatium_ai.application.agents.critic import CRITIC_CONFIG, CriticAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.orchestration.agent_bridge import critic_output_to_task_result, critic_to_agent_input

    harness = Harness(llm=llm)  # type: ignore[arg-type]
    agent = CriticAgent(harness, CRITIC_CONFIG)
    agent_input = critic_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-critic",
        thread_id="thread-critic",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return critic_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


async def run_formatter(task_input: object, llm: FakeLLMPort | SequentialFakeLLMPort):
    from palatium_ai.application.agents.formatter import FORMATTER_CONFIG, FormatterAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.orchestration.agent_bridge import (
        formatter_output_to_task_result,
        formatter_to_agent_input,
    )

    harness = Harness(llm=llm)  # type: ignore[arg-type]
    agent = FormatterAgent(harness, FORMATTER_CONFIG)
    agent_input = formatter_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-formatter",
        thread_id="thread-formatter",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return formatter_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


async def run_memory_keeper(task_input: object, llm: FakeLLMPort | SequentialFakeLLMPort):
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
    from palatium_ai.application.orchestration.agent_bridge import (
        memory_keeper_output_to_task_result,
        memory_keeper_to_agent_input,
    )

    harness = Harness(llm=llm)  # type: ignore[arg-type]
    agent = MemoryKeeperAgent(harness, MEMORY_KEEPER_CONFIG)
    agent_input = memory_keeper_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-keeper",
        thread_id=task_input.thread_id,  # type: ignore[arg-type]
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return memory_keeper_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


def make_researcher_agent(
    llm: FakeLLMPort | SequentialFakeLLMPort,
    mcp_registry: object | None = None,
    *,
    harness: object | None = None,
) -> ResearcherAgent:
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.researcher import RESEARCHER_CONFIG, ResearcherAgent

    resolved = harness or Harness(llm=llm)  # type: ignore[arg-type]
    return ResearcherAgent(
        resolved,  # type: ignore[arg-type]
        RESEARCHER_CONFIG,
        llm,  # type: ignore[arg-type]
        mcp_registry=mcp_registry,  # type: ignore[arg-type]
    )


def make_coder_agent(*, harness: object | None = None) -> CoderAgent:
    from palatium_ai.application.agents.coder import CODER_CONFIG, CoderAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=FakeLLMPort("{}"))
    return CoderAgent(resolved, CODER_CONFIG)  # type: ignore[arg-type]


def make_analyst_agent(*, harness: object | None = None) -> AnalystAgent:
    from palatium_ai.application.agents.analyst import ANALYST_CONFIG, AnalystAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=FakeLLMPort("{}"))
    return AnalystAgent(resolved, ANALYST_CONFIG)  # type: ignore[arg-type]


def make_continuation_agent(*, harness: object | None = None) -> ContextualizerAgent:
    from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=FakeLLMPort("{}"))
    return ContextualizerAgent(resolved, CONTEXTUALIZER_CONFIG)  # type: ignore[arg-type]


def make_weaving_agent(
    mcp_registry: object | None = None,
    *,
    harness: object | None = None,
) -> ContextWeaverAgent:
    from palatium_ai.application.agents.context_enricher import CONTEXT_WEAVER_CONFIG, ContextWeaverAgent
    from palatium_ai.application.agents.harness import Harness

    resolved = harness or Harness(llm=FakeLLMPort("{}"))
    return ContextWeaverAgent(resolved, CONTEXT_WEAVER_CONFIG, mcp_registry=mcp_registry)  # type: ignore[arg-type]


async def run_context_weaver(task_input: object, mcp_registry: object | None = None):
    from palatium_ai.application.agents.context_enricher import CONTEXT_WEAVER_CONFIG, ContextWeaverAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.orchestration.agent_bridge import (
        context_weaver_output_to_task_result,
        context_weaver_to_agent_input,
    )

    harness = Harness(llm=FakeLLMPort("{}"))
    agent = ContextWeaverAgent(harness, CONTEXT_WEAVER_CONFIG, mcp_registry=mcp_registry)  # type: ignore[arg-type]
    agent_input = context_weaver_to_agent_input(
        task_input,  # type: ignore[arg-type]
        trace_id="trace-weaver",
        thread_id="thread-weaver",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return context_weaver_output_to_task_result(
        output,
        task_id=task_input.task_id,  # type: ignore[arg-type]
        agent_role=agent.config.role,
    )


def make_dual_agent_stack(
    intent_response: str,
    contextualizer_response: str,
    extra_responses: list[str] | None = None,
) -> tuple[object, object, object, SequentialFakeLLMPort]:
    """Shared harness for Intent → Contextualizer graph order (P0.1).

    ``extra_responses`` are worker turns on the *same* harness: Researcher/analyst
    nodes receive ``harness=...`` and therefore call this sequential fake, not the
    per-agent ``FakeLLMPort``. A test that lets a follow-up reach the Researcher must
    append its synthesis envelope here or the queue runs dry mid-turn.
    """
    from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent

    llm = SequentialFakeLLMPort([intent_response, contextualizer_response, *(extra_responses or [])])
    harness = Harness(llm=llm)
    return (
        harness,
        ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG),
        IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG),
        llm,
    )


#: Маркеры живых прогонов, у которых есть **собственный** гейт (`live_formatter`,
#: `llm_live`): общий гейт `live` их не трогает, иначе `-m live_formatter` перестал бы
#: работать в документированной форме.
_LIVE_FAMILY_WITH_OWN_GATE = frozenset({"live_formatter", "llm_live"})

#: Токены `-m`-выражения, которыми оператор явно выбирает живые прогоны.
_LIVE_SELECTOR_TOKENS = frozenset({"live", "live_formatter", "llm_live"})


def selects_live_marker(markexpr: str) -> bool:
    """Выбрал ли оператор живые прогоны через ``-m`` (``-m live``, ``-m "live or slow"``).

    Разбор по токенам, а не подстрокой: ``live_formatter``/``llm_live`` — другие маркеры,
    а ``not live`` — это как раз отказ от живых прогонов. Гейт нужен, чтобы дефолтный
    ``pytest`` не уходил в сеть (маркер ``live`` обещает «opt-in», pyproject.toml).
    """
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", markexpr or "")
    for index, token in enumerate(tokens):
        if token not in _LIVE_SELECTOR_TOKENS:
            continue
        if index > 0 and tokens[index - 1] == "not":
            continue
        return True
    return False


def _apply_live_eval_gate(items: list[pytest.Item], *, markexpr: str) -> None:
    """Скипнуть `live`-тесты без opt-in (``PALATIUM_LIVE_EVAL=1`` или явный ``-m live``).

    Маркер `live` документирован как opt-in. Раньше гейт жил только в отдельных файлах:
    `tests/eval/test_vision_live.py` его не имел и в дефолтном прогоне шёл в сеть — без
    локального шлюза это красный `pytest` при полностью зелёном коде. Гейт централизован,
    чтобы новый live-тест нельзя было «забыть» закрыть.

    Проверка по маркеру, а не по ``item.keywords``: в keywords попадают id параметров и
    имена, поэтому тест с параметром ``"live"`` без маркера молча скипался бы.
    """
    from tests.eval.live_helpers import live_eval_enabled

    if live_eval_enabled() or selects_live_marker(markexpr):
        return
    skip_live_eval = pytest.mark.skip(reason="[live-optin] live suites are opt-in: PALATIUM_LIVE_EVAL=1 or -m live")
    for item in items:
        if item.get_closest_marker("live") is None:
            continue
        if any(item.get_closest_marker(marker) is not None for marker in _LIVE_FAMILY_WITH_OWN_GATE):
            continue
        item.add_marker(skip_live_eval)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip opt-in live suites unless the operator selected them."""
    import os

    markexpr = str(getattr(config.option, "markexpr", "") or "")

    _apply_live_eval_gate(items, markexpr=markexpr)

    if "live_formatter" not in markexpr or "not live_formatter" in markexpr:
        skip_formatter = pytest.mark.skip(
            reason="[live-formatter-optin] run explicitly: pytest -m live_formatter (needs QWEN_API_KEY)"
        )
        for item in items:
            if item.get_closest_marker("live_formatter") is not None:
                item.add_marker(skip_formatter)

    if os.environ.get("PALATIUM_EVAL_LIVE_JUDGE") != "1":
        skip_live = pytest.mark.skip(reason="[llm-optin] llm_live requires PALATIUM_EVAL_LIVE_JUDGE=1")
        for item in items:
            if item.get_closest_marker("llm_live") is not None:
                item.add_marker(skip_live)

    _assert_async_tests_are_marked(items)


def _assert_async_tests_are_marked(items: list[pytest.Item]) -> None:
    """Fail collection if an async test lacks @pytest.mark.asyncio (075).

    Under ``asyncio_mode = "strict"`` an unmarked ``async def`` test is not run.
    Silently not-running a test is worse than not having it, so this is a hard error.
    """
    import inspect

    unmarked = [
        item.nodeid
        for item in items
        if inspect.iscoroutinefunction(getattr(item, "function", None)) and item.get_closest_marker("asyncio") is None
    ]
    if unmarked:
        listing = "\n".join(f"  - {nodeid}" for nodeid in unmarked)
        message = 'Async tests must be decorated with @pytest.mark.asyncio (asyncio_mode = "strict", see 075):\n' + listing
        raise pytest.UsageError(message)
