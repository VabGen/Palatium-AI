# tests/unit/test_edms_ru_capability_binding.py

"""Live RU/EN capability binding for EDMS EVAL phrases (post-W7 lexicon + prefer)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.mcp.edms_eval_cases import EDMS_EVAL_CASES
from palatium_ai.domain.mcp.edms_lexicon import (
    prefer_edms_tool_name,
    text_has_archive_write_intent,
    text_has_document_id,
    text_has_employee_lookup_intent,
)
from tests.conftest import FakeMCPRegistry

_SAMPLE_UUID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"

# First-tool expectations that pure lexical+structural binding must hit.
# E7/E14 need thread-known id without UUID in text — out of resolve_best scope.
_FIRST_TOOL_CASES: tuple[tuple[str, str], ...] = (
    ("E1", "get_current_user"),
    ("E2", "get_current_user"),
    ("E3", "search_documents"),
    ("E4", "search_documents"),
    ("E5", "search_documents"),
    ("E6", "get_document"),
    # E8 «детали найденного документа» — card fetch; search is prior-turn context.
    ("E8", "get_document"),
    ("E9", "search_employees"),
    ("E10", "search_employees"),
    ("E11", "archive_document"),
    ("E12", "search_documents"),
    ("E13", "search_documents"),
    ("E28", "get_document"),
    ("E29", "get_employee"),
    ("E30", "search_tasks"),
    ("E31", "search_directory"),
    ("E44", "search_directory"),
    ("E45", "search_employees"),
    ("E46", "search_directory"),
    ("E47", "create_correspondent"),
    ("E17", "create_document"),
    ("E48", "attach_document_file"),
    ("E49", "register_document"),
    ("E50", "free_register_document"),
    ("E51", "bpmn_start_before"),
    ("E52", "bpmn_start_after"),
)


def _phrase_for_case(case_id: str) -> str:
    case = next(c for c in EDMS_EVAL_CASES if c.case_id == case_id)
    phrase = case.phrase_ru
    if "<uuid>" in phrase:
        return phrase.replace("<uuid>", _SAMPLE_UUID)
    return phrase


@pytest.mark.parametrize("case_id,expected_tool", _FIRST_TOOL_CASES)
@pytest.mark.asyncio()
async def test_eval_ru_phrase_binds_expected_first_tool(case_id: str, expected_tool: str) -> None:
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best(_phrase_for_case(case_id), ())
    assert bound is not None, f"{case_id}: no binding"
    assert bound.server_name == "edms"
    assert bound.tool_name == expected_tool


@pytest.mark.asyncio()
async def test_archive_slice_search_does_not_prefer_write() -> None:
    """«в архиве» is search (E13), not archive_document write intent."""
    assert text_has_archive_write_intent("Найди в архиве старые приказы") is False
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best("Найди в архиве старые приказы", ())
    assert bound is not None
    assert bound.tool_name == "search_documents"


def test_prefer_uuid_and_archive_write_order() -> None:
    tools = {"get_document", "archive_document", "search_documents"}
    assert prefer_edms_tool_name(f"Убери документ {_SAMPLE_UUID} в архив", tools) == "archive_document"
    assert prefer_edms_tool_name(f"Открой документ {_SAMPLE_UUID}", tools) == "get_document"
    assert prefer_edms_tool_name("Заархивируй найденный договор", tools) == "search_documents"
    assert text_has_document_id(f"id={_SAMPLE_UUID}") is True
    assert text_has_employee_lookup_intent("Найди сотрудника Иванова") is True
