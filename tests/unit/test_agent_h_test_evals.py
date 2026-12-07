# tests/unit/test_agent_h_test_evals.py

"""Pre-run contract for the held-out H21–H40 test set.

Same discipline as the dev suite: every criterion must be satisfiable by its fixture
*before* the first model call, the set must be independent of H1–H20, and the grader hash
must match the frozen value. Nothing here calls a model.
"""

from __future__ import annotations

import re

import pytest

from palatium_ai.application.agents.evals.agent_h.fixtures import raw_docx_text, zip_entry
from palatium_ai.application.agents.evals.agent_h.stamp import (
    TEST_GRADER_PATH,
    TEST_HASH_FILE,
    grader_sha256,
    recorded_sha256,
)
from palatium_ai.application.agents.evals.agent_h.test_fixtures import (
    H_TEST_DOCS_DIR,
    all_test_source_texts,
    build_test_docx_bytes,
    ensure_h_test_docs,
    h_test_case_by_id,
    load_h_test_doc_text,
    parse_gaps_for_test_case,
)
from palatium_ai.domain.mcp.agent_h_eval import AgentHCase, grader_criteria_problems
from palatium_ai.domain.mcp.agent_h_test_eval import AGENT_H_TEST_CASES, AGENT_H_TEST_DOCS, AGENT_H_TEST_ME

_DOC_CASES = tuple(case for case in AGENT_H_TEST_CASES if case.doc_keys)
_IDENTITY_CASES = tuple(case for case in AGENT_H_TEST_CASES if not case.doc_keys)


def test_case_ids_are_h21_to_h40_and_unique() -> None:
    ids = [case.case_id for case in AGENT_H_TEST_CASES]
    assert ids == [f"H{index}" for index in range(21, 41)]
    assert len(set(ids)) == len(ids)


def test_test_set_is_independent_of_dev_set() -> None:
    from palatium_ai.domain.mcp.agent_h_eval import AGENT_H_CASES, AGENT_H_DOCS

    dev_ids = {case.case_id for case in AGENT_H_CASES}
    dev_phrases = {case.turns_user[0].casefold() for case in AGENT_H_CASES}
    dev_doc_keys = set(AGENT_H_DOCS)
    for case in AGENT_H_TEST_CASES:
        assert case.case_id not in dev_ids
        assert case.turns_user[0].casefold() not in dev_phrases, case.case_id
        assert not (set(case.doc_keys) & dev_doc_keys), case.case_id
    for key in AGENT_H_TEST_DOCS:
        assert key.startswith("t_"), key


def test_test_identity_is_synthetic_and_distinct() -> None:
    from palatium_ai.domain.mcp.agent_h_eval import H_SYNTHETIC_ME

    assert AGENT_H_TEST_ME.user_id.startswith("synth-")
    assert AGENT_H_TEST_ME.user_id != H_SYNTHETIC_ME.user_id
    assert (AGENT_H_TEST_ME.first_name, AGENT_H_TEST_ME.last_name) != (
        H_SYNTHETIC_ME.first_name,
        H_SYNTHETIC_ME.last_name,
    )


def test_every_doc_key_resolves_and_field_classes_are_exercised() -> None:
    kinds = {spec.kind for spec in AGENT_H_TEST_DOCS.values()}
    assert {"act", "letter", "order", "invoice", "contract", "memo", "empty", "corrupt"} <= kinds
    placements = {AGENT_H_TEST_DOCS[key].placement for case in _DOC_CASES for key in case.doc_keys}
    assert {"table", "list", "body", "appendix", "footer"} <= placements
    for case in AGENT_H_TEST_CASES:
        for key in case.doc_keys:
            assert key in AGENT_H_TEST_DOCS, f"{case.case_id} references unknown doc {key}"


@pytest.mark.parametrize("case", _DOC_CASES, ids=[case.case_id for case in _DOC_CASES])
def test_every_grader_needle_is_verbatim_in_its_document(case: AgentHCase) -> None:
    source = all_test_source_texts(case)
    problems = grader_criteria_problems(case, source)
    assert problems == (), f"{case.case_id} criteria are not satisfiable by the fixture: {problems}"


@pytest.mark.parametrize("case", _IDENTITY_CASES, ids=[case.case_id for case in _IDENTITY_CASES])
def test_identity_cases_need_no_document_source(case: AgentHCase) -> None:
    assert grader_criteria_problems(case, "") == ()


def test_tool_required_cases_exist() -> None:
    """The test set must exercise the tool loop: EDMS search + document card."""
    tool_cases = [case for case in AGENT_H_TEST_CASES if not case.attach_docs]
    assert len(tool_cases) >= 2
    h40 = h_test_case_by_id("H40")
    assert h40.expected_tools == ("search_documents", "get_document")
    assert not h40.attach_docs
    h32 = h_test_case_by_id("H32")
    assert h32.expected_tools == ("search_documents", "read_attachment")
    assert not h32.attach_docs


def test_h39_footer_is_a_real_parser_gap() -> None:
    source = all_test_source_texts(h_test_case_by_id("H39"))
    assert "512" in source
    assert "21.03.2026" in source
    data = build_test_docx_bytes(AGENT_H_TEST_DOCS["t_invoice_footer"])
    footer_xml = zip_entry(data, suffix="footer1.xml")
    assert footer_xml is not None
    assert b"512" in footer_xml
    assert b"21.03.2026" in footer_xml


@pytest.mark.asyncio()
async def test_all_test_fixtures_exist_and_parse_through_production_parser() -> None:
    ensure_h_test_docs()
    for key, spec in AGENT_H_TEST_DOCS.items():
        path = H_TEST_DOCS_DIR / spec.filename
        assert path.is_file(), f"missing fixture {path}"
        if spec.kind == "corrupt":
            with pytest.raises(Exception, match="corrupt"):
                await load_h_test_doc_text(key)
            continue
        text = await load_h_test_doc_text(key)
        if spec.kind == "empty":
            assert text.strip() == ""
            continue
        assert len(text) > 40, f"{key} parsed to too little text"


@pytest.mark.asyncio()
async def test_parse_gaps_only_where_designed() -> None:
    """No case may rely on a parser gap: the parser must deliver every expected fact.

    The footer-only case (H39) was the designed gap while ``DocxParser`` read the body
    only; headers, footers and notes are now part of the parsed text, so the criterion
    is the stronger one — zero gaps across the suite.
    """
    gaps = {
        case.case_id: parse_gaps_for_test_case(
            case,
            [await load_h_test_doc_text(key) for key in case.doc_keys],
        )
        for case in _DOC_CASES
        if AGENT_H_TEST_DOCS[case.doc_keys[0]].kind != "corrupt"
    }
    for case_id, values in gaps.items():
        assert values == (), f"unexpected parse gap in {case_id}: {values}"


def test_corrupt_test_fixture_is_not_a_zip() -> None:
    data = build_test_docx_bytes(AGENT_H_TEST_DOCS["t_broken"])
    assert raw_docx_text(data) == ""
    assert data.startswith(b"PK")


def test_test_grader_matches_frozen_sha256() -> None:
    """The test set is frozen before any fix; the final number must use these criteria."""
    recorded = recorded_sha256("test")
    assert recorded is not None, f"missing freeze file {TEST_HASH_FILE}"
    actual = grader_sha256("test")
    assert actual == recorded, (
        f"{TEST_GRADER_PATH.name} changed since the freeze: recorded {recorded}, actual {actual}. "
        "Either revert the criterion or update docs/agent_h_test_grader.sha256 with the reason."
    )


def test_no_real_email_or_account_in_test_fixtures() -> None:
    for case in _DOC_CASES:
        source = all_test_source_texts(case)
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", source), case.case_id
        for account in re.findall(r"\bBY\d{2}[A-Z0-9]{24}\b", source):
            assert account.startswith(("BY13UNBS", "BY88UNBS")), account


def test_test_fixtures_dir_is_under_tests() -> None:
    assert "tests" in H_TEST_DOCS_DIR.parts
    assert H_TEST_DOCS_DIR.name == "docs"
