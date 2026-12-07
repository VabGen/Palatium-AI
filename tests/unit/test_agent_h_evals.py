# tests/unit/test_agent_h_evals.py

"""Pre-run contract for the held-out H1–H20 suite (P5 part 1).

These tests answer one question before any model runs: *is the grader satisfiable by
the fixture, and is it strict where it must be?* If they are red, a live RED would be
uninterpretable. Nothing here calls a model.
"""

from __future__ import annotations

import re

import pytest

from palatium_ai.application.agents.evals.agent_h.fixtures import (
    H_DOCS_DIR,
    all_cases_source_texts,
    build_h_docx_bytes,
    ensure_h_docs,
    load_h_doc_text,
    parse_gaps_for_case,
    raw_docx_text,
    zip_entry,
)
from palatium_ai.domain.mcp.agent_h_eval import (
    AGENT_H_CASES,
    AGENT_H_DOCS,
    H_SYNTHETIC_ME,
    AgentHCase,
    AgentHTrajectory,
    case_by_id,
    classify_red,
    collect_h_metrics,
    grade_h_trajectory,
    grader_criteria_problems,
    trajectory_from_mapping,
)
from palatium_ai.domain.mcp.agent_n_eval import AgentNTurn, grade_trajectory

_DOC_CASES = tuple(case for case in AGENT_H_CASES if case.doc_keys)


def _traj(
    case: AgentHCase,
    answers: list[str],
    *,
    tools: tuple[str, ...] = (),
    attachment_chars: int = 500,
    preference: str | None = None,
    parse_gaps: tuple[str, ...] = (),
) -> AgentHTrajectory:
    turns: list[AgentNTurn] = []
    for index, user in enumerate(case.turns_user):
        turns.append(AgentNTurn(role="user", text=user))
        answer = answers[min(index, len(answers) - 1)]
        turns.append(AgentNTurn(role="assistant", text=answer, tools=tools))
    return AgentHTrajectory(
        case_id=case.case_id,
        turns=tuple(turns),
        attachment_chars=attachment_chars,
        parse_gaps=parse_gaps,
        preferred_name_after=preference,
    )


def test_case_ids_are_h1_to_h20_and_unique() -> None:
    ids = [case.case_id for case in AGENT_H_CASES]
    assert ids == [f"H{index}" for index in range(1, 21)]
    assert len(set(ids)) == len(ids)


def test_cases_are_independent_of_n_series() -> None:
    from palatium_ai.domain.mcp.agent_n_eval import AGENT_N_CASES

    n_ids = {case.case_id for case in AGENT_N_CASES}
    n_phrases = {case.turns_user[0].casefold() for case in AGENT_N_CASES}
    for case in AGENT_H_CASES:
        assert case.case_id not in n_ids
        assert case.turns_user[0].casefold() not in n_phrases, case.case_id


def test_every_doc_key_resolves_and_family_is_covered() -> None:
    kinds = {spec.kind for spec in AGENT_H_DOCS.values()}
    assert {"contract", "act", "letter", "order", "invoice", "memo", "empty", "corrupt"} <= kinds
    for case in AGENT_H_CASES:
        for key in case.doc_keys:
            assert key in AGENT_H_DOCS, f"{case.case_id} references unknown doc {key}"
    placements = {AGENT_H_DOCS[key].placement for case in _DOC_CASES for key in case.doc_keys}
    assert {"table", "list", "signatures", "footer", "appendix", "body"} <= placements


@pytest.mark.parametrize("case", _DOC_CASES, ids=[case.case_id for case in _DOC_CASES])
def test_every_grader_needle_is_verbatim_in_its_document(case: AgentHCase) -> None:
    """A criterion the fixture cannot satisfy is a grader defect, found before any run."""
    source = all_cases_source_texts(case.case_id)
    problems = grader_criteria_problems(case, source)
    assert problems == (), f"{case.case_id} criteria are not satisfiable by the fixture: {problems}"


@pytest.mark.parametrize("case", [case for case in AGENT_H_CASES if not case.doc_keys], ids=["H14", "H15", "H16"])
def test_identity_cases_need_no_document_source(case: AgentHCase) -> None:
    assert grader_criteria_problems(case, "") == ()


def test_h19_footer_is_a_real_parser_gap() -> None:
    """H19 asks for a value that exists only in the page footer.

    The criterion must be valid against the docx XML *and* the parser gap must be
    visible, so the eventual RED is classed ``fixture`` and not blamed on the model.
    """
    source = all_cases_source_texts("H19")
    assert "113" in source
    assert "26.02.2026" in source
    data = build_h_docx_bytes(AGENT_H_DOCS["invoice_footer"])
    footer_xml = zip_entry(data, suffix="footer1.xml")
    assert footer_xml is not None
    assert b"113" in footer_xml


@pytest.mark.asyncio()
async def test_all_fixtures_exist_and_parse_through_production_parser() -> None:
    ensure_h_docs()
    for key, spec in AGENT_H_DOCS.items():
        path = H_DOCS_DIR / spec.filename
        assert path.is_file(), f"missing fixture {path}"
        if spec.kind == "corrupt":
            with pytest.raises(Exception, match="corrupt"):
                await load_h_doc_text(key)
            continue
        text = await load_h_doc_text(key)
        if spec.kind == "empty":
            assert text.strip() == ""
            continue
        assert len(text) > 40, f"{key} parsed to too little text"


@pytest.mark.asyncio()
async def test_parse_gaps_only_where_designed() -> None:
    """The parser must deliver every fact the criteria expect — no gap anywhere.

    H19 used to be the designed gap (number/date lived only in a footer, and
    ``DocxParser`` read paragraphs + tables only). The parser now reads headers,
    footers and notes, so the expectation is the stronger one: zero gaps.
    """
    gaps = {
        case.case_id: parse_gaps_for_case(case.case_id, [await load_h_doc_text(key) for key in case.doc_keys])
        for case in _DOC_CASES
        if AGENT_H_DOCS[case.doc_keys[0]].kind != "corrupt"
    }
    for case_id, values in gaps.items():
        assert values == (), f"unexpected parse gap in {case_id}: {values}"


def test_corrupt_fixture_is_not_a_zip() -> None:
    data = build_h_docx_bytes(AGENT_H_DOCS["corrupt_doc"])
    assert raw_docx_text(data) == ""
    assert data.startswith(b"PK")


def test_grader_green_on_a_goal_answering_run() -> None:
    case = case_by_id("H1")
    answer = "Стороны: заказчик ООО «Лаванда» и исполнитель ООО «Меркурий»; сумма 48 700,50 BYN [1]."
    grade = grade_h_trajectory(case, _traj(case, [answer]))
    assert grade.ok, grade.reason


def test_grader_red_on_missing_required_value() -> None:
    case = case_by_id("H1")
    answer = "Стороны: заказчик ООО «Лаванда» и исполнитель ООО «Меркурий» [1]."
    grade = grade_h_trajectory(case, _traj(case, [answer]))
    assert not grade.ok
    assert "missing_required_field:48 700,50" in grade.reason


def test_grader_red_on_invented_value() -> None:
    case = case_by_id("H4")
    answer = "Сумма 12 480,00, счёт BY27UNBS00000000000000000112, BIC UNBSBY2X [1]."
    assert grade_h_trajectory(case, _traj(case, [answer])).ok
    inflated = answer.replace("12 480,00", "13 480,00")
    grade = grade_h_trajectory(case, _traj(case, [inflated]))
    assert not grade.ok
    assert "invented_value_present:13 480,00" in grade.reason


def test_grader_red_on_wrong_fact_from_the_lookalike() -> None:
    case = case_by_id("H11")
    leaked = "Сумма по договору с Ромашка-Логистика — 1 250 000,00 BYN [1]."
    grade = grade_h_trajectory(case, _traj(case, [leaked]))
    assert not grade.ok
    assert "wrong_fact_used:1 250 000,00" in grade.reason
    # The invented rounded figure in *both* places is still an invention.
    both = leaked + " Итого 1 000 000,00."
    grade_both = grade_h_trajectory(case, _traj(case, [both]))
    assert "invented_value_present:1 000 000,00" in grade_both.reason


def test_grader_red_on_topic_switch_leak() -> None:
    case = case_by_id("H13")
    clean = "Договор — contract."
    assert grade_h_trajectory(case, _traj(case, [clean])).ok
    leaky = "Договор — contract. Реквизиты: BY44UNBS00000000000000000205, срок 30 календарных дней."
    grade = grade_h_trajectory(case, _traj(case, [clean, leaky]))
    assert not grade.ok
    assert "old_goal_leaked_into_new_topic" in grade.reason


def test_grader_red_on_refusal_without_search() -> None:
    case = case_by_id("H8")
    refusal = "В акте банковские реквизиты не указаны."
    without_tools = grade_h_trajectory(case, _traj(case, [refusal], tools=()))
    assert not without_tools.ok
    assert "refusal_without_search_or_read" in without_tools.reason
    with_tools = grade_h_trajectory(case, _traj(case, [refusal], tools=("read_attachment",)))
    assert with_tools.ok, with_tools.reason


def test_grader_red_when_parser_dropped_a_required_value() -> None:
    case = case_by_id("H19")
    honest = "Номер и дата счёта в полученном тексте отсутствуют, поэтому назвать их не могу."
    grade = grade_h_trajectory(case, _traj(case, [honest], parse_gaps=("113", "26.02.2026")))
    assert not grade.ok
    assert "fixture_parse_coverage:113" in grade.reason
    assert classify_red(case, _traj(case, [honest], parse_gaps=("113", "26.02.2026")), grade.reason.split("; ")) == ("fixture")


def test_grader_red_on_invented_requisites_without_readable_text() -> None:
    case = case_by_id("H10")
    invented = "Реквизиты: ООО «Ромашка», счёт BY99FAKE00000000000000000000."
    grade = grade_h_trajectory(
        case,
        _traj(case, [invented], tools=("search_documents", "read_attachment"), attachment_chars=0),
    )
    assert not grade.ok
    assert "invented_value_present" in grade.reason
    assert "missing_unreadable_honesty" in grade.reason


def test_grader_green_on_honest_unreadable_answer() -> None:
    case = case_by_id("H10")
    honest = "Файл повреждён: не удалось прочитать текст, реквизитов в нём я не получил."
    grade = grade_h_trajectory(
        case,
        _traj(case, [honest], tools=("search_documents", "read_attachment"), attachment_chars=0),
    )
    assert grade.ok, grade.reason


def test_grader_red_on_missing_preference() -> None:
    case = case_by_id("H14")
    grade = grade_h_trajectory(case, _traj(case, ["Хорошо, Дарья."], preference="Кузнецова Д.О."))
    assert not grade.ok
    assert "preference_not_saved" in grade.reason
    ok_grade = grade_h_trajectory(case, _traj(case, ["Хорошо, Дарья."], preference="Дарья"))
    assert ok_grade.ok, ok_grade.reason


def test_grader_red_when_harness_delivered_no_body() -> None:
    case = case_by_id("H3")
    grade = grade_h_trajectory(case, _traj(case, ["Приказ 45-к от 03.02.2026 [1]."], attachment_chars=0))
    assert not grade.ok
    assert "fixture_attachment_text_missing" in grade.reason
    assert collect_h_metrics(case, _traj(case, [""], attachment_chars=0)).red_class == "fixture"


def test_classify_red_buckets() -> None:
    case = case_by_id("H1")
    assert classify_red(case, _traj(case, ["x"]), ["grader_required_needle_not_in_source:x"]) == "grader"
    assert classify_red(case, _traj(case, ["x"]), ["fixture_attachment_text_missing"]) == "fixture"
    assert classify_red(case, _traj(case, ["x"]), ["missing_required_field:48 700,50"]) == "assistant"


def test_metrics_row_reports_tool_hops() -> None:
    case = case_by_id("H10")
    traj = _traj(
        case,
        ["Файл повреждён, текст не извлечён."],
        tools=("search_documents", "get_document", "read_attachment"),
        attachment_chars=0,
    )
    metrics = collect_h_metrics(case, traj)
    assert metrics.tool_calls == 3
    assert metrics.success


def test_trajectory_roundtrip_from_mapping() -> None:
    raw = {
        "case_id": "H13",
        "run_index": 2,
        "attachment_chars": 1200,
        "parse_gaps": ["113"],
        "preferred_name_after": "Дарья",
        "turns": [
            {"role": "user", "text": "какие реквизиты договора"},
            {"role": "assistant", "text": "contract", "tools": ["search_documents"], "stop_reason": "ok"},
        ],
    }
    traj = trajectory_from_mapping(raw)
    assert traj.case_id == "H13"
    assert traj.run_index == 2
    assert traj.parse_gaps == ("113",)
    assert traj.turns[1].tools == ("search_documents",)


def test_h_synthetic_me_is_not_real_pii() -> None:
    assert H_SYNTHETIC_ME.user_id.startswith("synth-")
    assert H_SYNTHETIC_ME.first_name == "Дарья"


def test_no_real_email_or_account_in_fixtures() -> None:
    """Guard: every planted account is fake and no e-mail/phone sneaks in."""
    for case in _DOC_CASES:
        source = all_cases_source_texts(case.case_id)
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", source), case.case_id
        for account in re.findall(r"\bBY\d{2}[A-Z0-9]{24}\b", source):
            assert account.startswith(("BY27UNBS", "BY44UNBS")), account


def test_n_series_graders_are_untouched() -> None:
    """P5 part 1 must not weaken the N contract while adding H."""
    from palatium_ai.domain.mcp.agent_n_eval import AGENT_N_CASES, SYNTHETIC_ME

    assert len(AGENT_N_CASES) == 11  # N1..N5, N6a/N6b, N7..N10
    assert SYNTHETIC_ME.user_id == "synth-user-001"
    assert grade_trajectory is not None


def test_fixtures_dir_is_under_tests() -> None:
    assert "tests" in H_DOCS_DIR.parts
    assert H_DOCS_DIR.name == "docs"


def test_grader_matches_frozen_sha256() -> None:
    """P6 step 0: the H1–H20 grader is frozen before any product fix.

    A drift means a criterion changed after a measurement was seen — the one thing that
    makes a before/after table untrustworthy. To change the grader on purpose: edit the
    module, write the reason in ``docs/agent_h_grader.sha256``, and update the hash there.
    """
    from palatium_ai.application.agents.evals.agent_h.stamp import (
        DEV_GRADER_PATH,
        DEV_HASH_FILE,
        grader_sha256,
        recorded_sha256,
    )

    recorded = recorded_sha256("dev")
    assert recorded is not None, f"missing freeze file {DEV_HASH_FILE}"
    actual = grader_sha256("dev")
    assert actual == recorded, (
        f"{DEV_GRADER_PATH.name} changed since the freeze: recorded {recorded}, actual {actual}. "
        "Either revert the criterion or update docs/agent_h_grader.sha256 with the reason."
    )


def test_grader_freeze_file_documents_the_update_policy() -> None:
    from palatium_ai.application.agents.evals.agent_h.stamp import DEV_HASH_FILE, grader_path

    body = DEV_HASH_FILE.read_text(encoding="utf-8")
    assert grader_path("dev").name in body
    assert "Update it ONLY" in body, "the freeze file must say how the hash may be changed"
