"""Шаг 2 / G2: имя файла треда не становится запросом поиска по СЭД или базе знаний.

Правило проверяется на том, что платформа **точно** знает — заголовках конвертов хода
(``source=attachment:<uuid>:<имя>``), — и на словах пользователя этого хода. Ни один
кейс не зависит от формулировки просьбы.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps, build_mcp_tool_arguments
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.attachments.fence_source import attachment_fence_source
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.search_query import (
    DOCUMENT_SEARCH_TOOLS,
    SearchQueryPolicy,
    attachment_titles,
)

_FILE_ID = UUID("11111111-1111-4111-8111-111111111111")
_OTHER_ID = UUID("22222222-2222-4222-8222-222222222222")
_TITLE = "Договор поставки 2025.docx"


def _fence(filename: str, *, attachment_id: UUID = _FILE_ID, body: str = "тело вложения") -> str:
    return wrap_untrusted_tool_output(
        body,
        source=attachment_fence_source(attachment_id=attachment_id, filename=filename),
    )


def test_attachment_titles_come_from_the_fence_headers() -> None:
    titles = attachment_titles(_fence(_TITLE) + "\n" + _fence("Смета.xlsx", attachment_id=_OTHER_ID))
    # Грамматика конверта заменяет пробелы/знаки в ``source`` на ``_`` — это и есть
    # то, что платформа знает о названии.
    assert titles == ("Договор_поставки_2025.docx", "Смета.xlsx")


def test_title_added_by_the_platform_is_removed_from_the_search_query() -> None:
    scoped = SearchQueryPolicy.for_retrieval(
        query_text="подготовь сводку по Договор поставки 2025",
        raw_user_text="подготовь сводку",
        attachment_titles=("Договор_поставки_2025.docx",),
    )
    assert scoped.changed
    assert "Договор" not in scoped.text
    assert "сводку" in scoped.text


def test_title_the_person_typed_this_turn_stays() -> None:
    """Человек сам назвал файл — это его слова, а не добавка платформы."""
    scoped = SearchQueryPolicy.for_retrieval(
        query_text="найди договор поставки 2025 в СЭД",
        raw_user_text="найди договор поставки 2025 в СЭД",
        attachment_titles=("Договор_поставки_2025.docx",),
    )
    assert scoped.changed is False
    assert scoped.text == "найди договор поставки 2025 в СЭД"


def test_underscore_variant_and_extension_are_both_recognised() -> None:
    with_underscore = SearchQueryPolicy.for_retrieval(
        query_text="сводка по Договор_поставки_2025",
        raw_user_text="сводка",
        attachment_titles=("Договор_поставки_2025.docx",),
    )
    with_extension = SearchQueryPolicy.for_retrieval(
        query_text="сводка по Договор поставки 2025.docx за год",
        raw_user_text="сводка",
        attachment_titles=("Договор_поставки_2025.docx",),
    )
    assert "Договор_поставки_2025" not in with_underscore.text
    assert with_extension.text == "сводка по за год"


def test_query_that_is_only_the_file_name_is_reported_empty() -> None:
    """Такой ход — чтение файла (шаг 5), а не поиск по корпусу: снимать нечего."""
    scoped = SearchQueryPolicy.for_retrieval(
        query_text="Договор поставки 2025",
        raw_user_text="",
        attachment_titles=("Договор_поставки_2025.docx",),
    )
    assert scoped.changed
    assert scoped.text == ""


def test_unrelated_query_is_untouched() -> None:
    scoped = SearchQueryPolicy.for_retrieval(
        query_text="сколько сотрудников в отделе продаж",
        raw_user_text="сколько сотрудников в отделе продаж",
        attachment_titles=("Смета.xlsx",),
    )
    assert scoped.changed is False
    assert scoped.text == "сколько сотрудников в отделе продаж"


def test_only_document_search_tools_are_in_scope() -> None:
    assert frozenset({"search_documents", "search_knowledge"}) == DOCUMENT_SEARCH_TOOLS


class _CapturingBuilder:
    """Запоминает текст, который ушёл в сборщик аргументов."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def build_arguments(self, **kwargs: object) -> dict[str, object]:
        text = str(kwargs["user_text"])
        self.texts.append(text)
        return {"query": text}


def _deps(builder: _CapturingBuilder) -> McpPathDeps:
    return McpPathDeps(
        config=AgentConfig(name="researcher", role="researcher", model_tier="mid", temperature=0.0),
        harness=object(),  # type: ignore[arg-type]
        mcp_registry=object(),  # type: ignore[arg-type]
        capability_index=object(),  # type: ignore[arg-type]
        tool_executor=object(),  # type: ignore[arg-type]
        argument_builder=builder,  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
    )


def _input(*, user_text: str, raw_user_text: str, untrusted_context: str) -> ResearcherInput:
    packet = ContextPacket(
        task_id="t1",
        user_text=user_text,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="search",
        requires_mcp=True,
        execution_plan=ToolExecutionPlan(
            strategy="direct_tool_call",
            capability="documents",
            server_name="edms",
            tool_name="search_documents",
            requires_tool_call=True,
            rationale="test",
        ),
        context_summary="search",
        untrusted_context=untrusted_context,
    )
    return ResearcherInput(task_id="t1", context_packet=packet, raw_user_text=raw_user_text)


@pytest.mark.asyncio()
@pytest.mark.parametrize("tool_name", ("search_documents", "search_knowledge"))
async def test_wiring_strips_the_platform_added_title_for_search_tools(tool_name: str) -> None:
    builder = _CapturingBuilder()
    task_input = _input(
        user_text="подготовь сводку по Договор поставки 2025",
        raw_user_text="подготовь сводку",
        untrusted_context=_fence(_TITLE),
    )
    await build_mcp_tool_arguments(
        _deps(builder),
        task_input,
        AgentContext(thread_id="th1", user_id="u1"),
        "edms",
        tool_name,
        descriptor=object(),  # type: ignore[arg-type]
        task_uuid=UUID("33333333-3333-4333-8333-333333333333"),
    )
    assert builder.texts == ["подготовь сводку по"]


@pytest.mark.asyncio()
async def test_wiring_keeps_the_title_the_person_typed() -> None:
    builder = _CapturingBuilder()
    task_input = _input(
        user_text="найди договор поставки 2025 в СЭД",
        raw_user_text="найди договор поставки 2025 в СЭД",
        untrusted_context=_fence(_TITLE),
    )
    await build_mcp_tool_arguments(
        _deps(builder),
        task_input,
        AgentContext(thread_id="th1", user_id="u1"),
        "edms",
        "search_documents",
        descriptor=object(),  # type: ignore[arg-type]
        task_uuid=UUID("33333333-3333-4333-8333-333333333333"),
    )
    assert builder.texts == ["найди договор поставки 2025 в СЭД"]


@pytest.mark.asyncio()
async def test_wiring_leaves_tools_outside_the_scope_alone() -> None:
    builder = _CapturingBuilder()
    task_input = _input(
        user_text="подготовь сводку по Договор поставки 2025",
        raw_user_text="подготовь сводку",
        untrusted_context=_fence(_TITLE),
    )
    await build_mcp_tool_arguments(
        _deps(builder),
        task_input,
        AgentContext(thread_id="th1", user_id="u1"),
        "edms",
        "get_current_user",
        descriptor=object(),  # type: ignore[arg-type]
        task_uuid=UUID("33333333-3333-4333-8333-333333333333"),
    )
    assert builder.texts == ["подготовь сводку по Договор поставки 2025"]
