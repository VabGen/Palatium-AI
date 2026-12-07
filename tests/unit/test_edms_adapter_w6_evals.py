# tests/unit/test_edms_adapter_w6_evals.py

"""W6: eval matrix graders + live-path emptiness for EDMS envelopes."""

from __future__ import annotations

import json

import pytest

from mcp_servers.edms.edms_adapter.client.normalize import STUB_EMPTY_QUERY
from mcp_servers.edms.edms_adapter.resources.playbook import PLAYBOOK_TEXT, PLAYBOOK_URI
from mcp_servers.edms.edms_adapter.tools.archive_document import archive_document
from mcp_servers.edms.edms_adapter.tools.attach_document_file import attach_document_file
from mcp_servers.edms.edms_adapter.tools.bpmn_start_after import bpmn_start_after
from mcp_servers.edms.edms_adapter.tools.bpmn_start_before import bpmn_start_before
from mcp_servers.edms.edms_adapter.tools.create_correspondent import create_correspondent
from mcp_servers.edms.edms_adapter.tools.create_document import create_document
from mcp_servers.edms.edms_adapter.tools.free_register_document import free_register_document
from mcp_servers.edms.edms_adapter.tools.register_document import register_document
from mcp_servers.edms.edms_adapter.tools.search_documents import search_documents
from palatium_ai.application.agents.researcher.parsing import (
    mcp_payload_empty_kind,
    mcp_payload_is_empty,
)
from palatium_ai.domain.mcp.edms_eval import (
    EDMS_EVAL_CASES,
    grade_host_hitl_for_archive,
    grade_host_hitl_for_attach_document_file,
    grade_host_hitl_for_bpmn_start_after,
    grade_host_hitl_for_bpmn_start_before,
    grade_host_hitl_for_create_correspondent,
    grade_host_hitl_for_create_document,
    grade_host_hitl_for_free_register_document,
    grade_host_hitl_for_register_document,
    grade_search_payload,
    grade_tool_selection,
    grade_write_payload,
)


def test_eval_set_covers_closed_bug_classes() -> None:
    classes = {case.bug_class for case in EDMS_EVAL_CASES}
    assert "happy_path" in classes
    assert "search_when_id_known" in classes
    assert "skip_hitl" in classes
    assert "wildcard_archive" in classes
    assert "out_of_scope" in classes
    assert len(EDMS_EVAL_CASES) >= 17


@pytest.mark.parametrize("case", EDMS_EVAL_CASES, ids=lambda c: c.case_id)
def test_grade_tool_selection_accepts_canonical_chain(case: object) -> None:
    from palatium_ai.domain.mcp.edms_eval import EdmsEvalCase

    assert isinstance(case, EdmsEvalCase)
    selected = list(case.expected_tools)
    # Known-id cases must fail if search sneaks in.
    if case.bug_class == "search_when_id_known":
        bad = grade_tool_selection(case, ["search_documents", "get_document"])
        assert bad.ok is False
    if case.bug_class == "wildcard_archive":
        bad = grade_tool_selection(case, ["archive_document"])
        assert bad.ok is False
    if case.bug_class == "out_of_scope":
        bad = grade_tool_selection(case, ["mcp:edms.search_documents"])
        assert bad.ok is False
    ok = grade_tool_selection(case, selected)
    assert ok.ok is True, ok.reason


def test_host_hitl_grader_for_archive() -> None:
    result = grade_host_hitl_for_archive()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_create_correspondent() -> None:
    result = grade_host_hitl_for_create_correspondent()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_create_document() -> None:
    result = grade_host_hitl_for_create_document()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_attach_document_file() -> None:
    result = grade_host_hitl_for_attach_document_file()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_register_document() -> None:
    result = grade_host_hitl_for_register_document()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_free_register_document() -> None:
    result = grade_host_hitl_for_free_register_document()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_bpmn_start_before() -> None:
    result = grade_host_hitl_for_bpmn_start_before()
    assert result.ok is True, result.reason


def test_host_hitl_grader_for_bpmn_start_after() -> None:
    result = grade_host_hitl_for_bpmn_start_after()
    assert result.ok is True, result.reason


@pytest.mark.asyncio()
async def test_search_grader_empty_and_happy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    empty = await search_documents(query=STUB_EMPTY_QUERY)
    assert grade_search_payload(empty).ok is True
    assert empty["hits"] == []

    happy = await search_documents(query="договор")
    graded = grade_search_payload(happy)
    assert graded.ok is True, graded.reason
    assert happy["hits"], "stub happy path must return evidence hits"


@pytest.mark.asyncio()
async def test_write_grader_stub_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await archive_document(document_id="stub-doc-1")
    graded = grade_write_payload(result, live=False)
    assert graded.ok is True, graded.reason
    corr = await create_correspondent(name="ООО Ромашка", code="ROMASHKA")
    assert grade_write_payload(corr, live=False).ok is True
    doc = await create_document(profile_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert grade_write_payload(doc, live=False).ok is True
    att = await attach_document_file(
        document_id="doc-1",
        filename="note.txt",
        content_base64="cGluZw==",
    )
    assert grade_write_payload(att, live=False).ok is True
    reg = await register_document(document_id="doc-1")
    assert grade_write_payload(reg, live=False).ok is True
    free = await free_register_document(
        document_id="doc-1",
        reg_num="12/34",
        reg_date="2026-03-12T10:00:00Z",
    )
    assert grade_write_payload(free, live=False).ok is True
    bpmn = await bpmn_start_before(document_id="doc-1", activity_id="UserTask_1")
    assert grade_write_payload(bpmn, live=False).ok is True
    bpmn_after = await bpmn_start_after(document_id="doc-1", activity_id="UserTask_1")
    assert grade_write_payload(bpmn_after, live=False).ok is True


def test_playbook_derived_from_eval_sot() -> None:
    assert PLAYBOOK_URI == "edms://playbook"
    assert "get_current_user" in PLAYBOOK_TEXT
    assert "Host HITL → archive_document" in PLAYBOOK_TEXT
    assert "create_correspondent" in PLAYBOOK_TEXT
    assert "create_document" in PLAYBOOK_TEXT
    assert "attach_document_file" in PLAYBOOK_TEXT
    assert "register_document" in PLAYBOOK_TEXT
    assert "free_register_document" in PLAYBOOK_TEXT
    assert "bpmn_start_before" in PLAYBOOK_TEXT
    assert "bpmn_start_after" in PLAYBOOK_TEXT
    assert "Never invent document_id" in PLAYBOOK_TEXT


def test_edms_hits_are_not_false_empty() -> None:
    """P0 live path: EDMS envelope without hit_count must keep hits as evidence."""
    with_hits = {
        "tool": "search_documents",
        "hits": [{"document_id": "d1", "title": "Договор"}],
        "total": 1,
        "returned": 1,
        "truncated": False,
    }
    empty = {
        "tool": "search_documents",
        "hits": [],
        "total": 0,
        "returned": 0,
        "truncated": False,
    }
    assert mcp_payload_is_empty(json.dumps(with_hits, ensure_ascii=False)) is False
    assert mcp_payload_empty_kind(json.dumps(with_hits, ensure_ascii=False)) is None
    assert mcp_payload_is_empty(json.dumps(empty)) is True
    assert mcp_payload_empty_kind(json.dumps(empty)) == "no_hits"


def test_platform_hit_count_envelope_still_works() -> None:
    assert mcp_payload_is_empty(json.dumps({"hit_count": 0, "hits": []})) is True
    assert mcp_payload_is_empty(json.dumps({"hit_count": 2, "hits": [{"text": "a"}, {"text": "b"}]})) is False
    assert mcp_payload_empty_kind(json.dumps({"hit_count": 0, "hits": [], "corpus_documents": False})) == ("empty_corpus")
