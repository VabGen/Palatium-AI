# tests/unit/test_agent_h_heldout_evals.py

"""Pre-run contract for the held-out H41–H60 set.

Every criterion must be satisfiable by its fixture *before* the first model call, the set
must be independent of H1–H40, the new layouts must survive the production parser, and the
grader hash must match the frozen value. Nothing here calls a model.
"""

from __future__ import annotations

import re

import pytest

from palatium_ai.application.agents.evals.agent_h.fixtures import raw_docx_text, zip_entry
from palatium_ai.application.agents.evals.agent_h.heldout_fixtures import (
    HELDOUT_DOCS_DIR,
    all_heldout_source_texts,
    build_heldout_docx_bytes,
    ensure_heldout_docs,
    h_heldout_case_by_id,
    heldout_doc_spec,
    load_heldout_doc_text,
    parse_gaps_for_heldout_case,
)
from palatium_ai.application.agents.evals.agent_h.stamp import (
    HELDOUT_GRADER_PATH,
    HELDOUT_HASH_FILE,
    grader_sha256,
    recorded_sha256,
)
from palatium_ai.domain.mcp.agent_h_eval import AgentHCase, grader_criteria_problems
from palatium_ai.domain.mcp.agent_h_heldout_eval import HELDOUT_CASES, HELDOUT_DOCS, HELDOUT_ME

_DOC_CASES = tuple(case for case in HELDOUT_CASES if case.doc_keys)
_IDENTITY_CASES = tuple(case for case in HELDOUT_CASES if not case.doc_keys)


def test_case_ids_are_h41_to_h60_and_unique() -> None:
    ids = [case.case_id for case in HELDOUT_CASES]
    assert ids == [f"H{index}" for index in range(41, 61)]
    assert len(set(ids)) == len(ids)


def test_heldout_set_is_independent_of_dev_and_test_sets() -> None:
    from palatium_ai.domain.mcp.agent_h_eval import AGENT_H_CASES, AGENT_H_DOCS
    from palatium_ai.domain.mcp.agent_h_test_eval import AGENT_H_TEST_CASES, AGENT_H_TEST_DOCS

    known_ids = {case.case_id for case in (*AGENT_H_CASES, *AGENT_H_TEST_CASES)}
    known_phrases = {case.turns_user[0].casefold() for case in (*AGENT_H_CASES, *AGENT_H_TEST_CASES)}
    known_docs = {*AGENT_H_DOCS, *AGENT_H_TEST_DOCS}
    for case in HELDOUT_CASES:
        assert case.case_id not in known_ids
        assert case.turns_user[0].casefold() not in known_phrases, case.case_id
        assert not (set(case.doc_keys) & known_docs), case.case_id


def test_heldout_identity_is_synthetic_and_distinct() -> None:
    from palatium_ai.domain.mcp.agent_h_eval import H_SYNTHETIC_ME
    from palatium_ai.domain.mcp.agent_h_test_eval import AGENT_H_TEST_ME

    assert HELDOUT_ME.user_id.startswith("synth-")
    assert HELDOUT_ME.user_id not in {H_SYNTHETIC_ME.user_id, AGENT_H_TEST_ME.user_id}
    assert (HELDOUT_ME.first_name, HELDOUT_ME.last_name) not in {
        (H_SYNTHETIC_ME.first_name, H_SYNTHETIC_ME.last_name),
        (AGENT_H_TEST_ME.first_name, AGENT_H_TEST_ME.last_name),
    }


def test_new_document_types_and_layouts_are_exercised() -> None:
    kinds = {spec.doc_kind for spec in HELDOUT_DOCS.values()}
    assert {
        "lease",
        "power_of_attorney",
        "consignment_note",
        "reconciliation_act",
        "claim_letter",
        "travel_order",
        "estimate",
    } <= kinds
    placements = {HELDOUT_DOCS[key].placement for case in _DOC_CASES for key in case.doc_keys}
    assert {"two_column", "list", "header", "footer", "footnote", "sdt", "table"} <= placements
    for case in HELDOUT_CASES:
        for key in case.doc_keys:
            assert key in HELDOUT_DOCS, f"{case.case_id} references unknown doc {key}"


@pytest.mark.parametrize("case", _DOC_CASES, ids=[case.case_id for case in _DOC_CASES])
def test_every_grader_needle_is_verbatim_in_its_document(case: AgentHCase) -> None:
    problems = grader_criteria_problems(case, all_heldout_source_texts(case))
    assert problems == (), f"{case.case_id} criteria are not satisfiable by the fixture: {problems}"


@pytest.mark.parametrize("case", _IDENTITY_CASES, ids=[case.case_id for case in _IDENTITY_CASES])
def test_identity_cases_need_no_document_source(case: AgentHCase) -> None:
    assert grader_criteria_problems(case, "") == ()


def test_two_column_lease_keeps_both_parties_on_their_own_row() -> None:
    data = build_heldout_docx_bytes(heldout_doc_spec("h4_lease_two_col").as_h_doc_spec())
    text = raw_docx_text(data)
    assert "Арендодатель" in text
    assert "ООО «Липа»" in text
    assert "ООО «Кедр»" in text


def test_header_only_requisites_are_not_in_the_body_part() -> None:
    """The waybill number/date live only in the header — the parser must still deliver them."""
    data = build_heldout_docx_bytes(heldout_doc_spec("h4_waybill").as_h_doc_spec())
    body_xml = zip_entry(data, suffix="document.xml")
    header_xml = zip_entry(data, suffix="header1.xml")
    assert body_xml is not None
    assert header_xml is not None
    assert "ТН-308".encode() not in body_xml
    assert "ТН-308".encode() in header_xml


def test_footnote_only_amount_is_outside_the_body_part() -> None:
    data = build_heldout_docx_bytes(heldout_doc_spec("h4_claim").as_h_doc_spec())
    body_xml = zip_entry(data, suffix="document.xml")
    notes_xml = zip_entry(data, suffix="footnotes.xml")
    assert body_xml is not None
    assert notes_xml is not None
    assert b"4 700,00 BYN" not in body_xml
    assert b"4 700,00 BYN" in notes_xml


def test_empty_scan_fixture_parses_to_no_text() -> None:
    data = build_heldout_docx_bytes(heldout_doc_spec("h4_blank").as_h_doc_spec())
    assert raw_docx_text(data).strip() == ""


@pytest.mark.asyncio()
async def test_all_heldout_fixtures_exist_and_parse_through_production_parser() -> None:
    ensure_heldout_docs()
    for key, spec in HELDOUT_DOCS.items():
        path = HELDOUT_DOCS_DIR / spec.filename
        assert path.is_file(), f"missing fixture {path}"
        text = await load_heldout_doc_text(key)
        if spec.h_kind == "empty":
            assert text.strip() == ""
            continue
        assert len(text) > 40, f"{key} parsed to too little text"


@pytest.mark.asyncio()
async def test_parse_gaps_are_zero_for_every_heldout_case() -> None:
    """No case may rely on a parser gap: the parser must deliver every expected fact."""
    gaps = {
        case.case_id: parse_gaps_for_heldout_case(
            case,
            [await load_heldout_doc_text(key) for key in case.doc_keys],
        )
        for case in _DOC_CASES
        if HELDOUT_DOCS[case.doc_keys[0]].h_kind != "empty"
    }
    for case_id, values in gaps.items():
        assert values == (), f"unexpected parse gap in {case_id}: {values}"


def test_heldout_grader_matches_frozen_sha256() -> None:
    """The set is frozen before the first run; the final number must use these criteria."""
    recorded = recorded_sha256("heldout")
    assert recorded is not None, f"missing freeze file {HELDOUT_HASH_FILE}"
    actual = grader_sha256("heldout")
    assert actual == recorded, (
        f"{HELDOUT_GRADER_PATH.name} changed since the freeze: recorded {recorded}, actual {actual}. "
        "Either revert the criterion or update docs/agent_h_heldout_grader.sha256 with the reason."
    )


def test_no_real_email_or_account_in_heldout_fixtures() -> None:
    for case in _DOC_CASES:
        source = all_heldout_source_texts(case)
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", source), case.case_id
        for account in re.findall(r"\bBY\d{2}[A-Z0-9]{24}\b", source):
            assert account.startswith(("BY51RUBI",)), account


def test_heldout_fixtures_dir_is_under_tests() -> None:
    assert "tests" in HELDOUT_DOCS_DIR.parts
    assert HELDOUT_DOCS_DIR.name == "docs"


def test_follow_up_and_topic_switch_cases_exist() -> None:
    assert h_heldout_case_by_id("H55").bug_class == "follow_up"
    assert h_heldout_case_by_id("H56").bug_class == "topic_switch"
    assert h_heldout_case_by_id("H60").bug_class == "follow_up"
