"""The prepared v2 grader decides "honest empty search" structurally (owner, 2026-12-08).

v2 is not applied: the frozen v1 grader and its hash are untouched. These tests pin the
one check that would change — ``no_empty_claim`` — against the shapes seen in the L set,
including the synonym pair that made v1 pass or fail on wording alone.
"""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_l.grader import run_check
from palatium_ai.application.agents.evals.agent_l.grader_v2 import (
    ToolResultFact,
    check_honest_empty_search,
    failed_checks_v2,
    run_check_v2,
    unverifiable_checks_v2,
)

_POLYCLINIC = "10-я городская поликлиника"
_DOCS = (
    {
        "document_id": "b1c1a6a8-0a55-4a5e-9d37-1d1e7c2a9f01",
        "title": "Договор поставки",
        "reg_number": "ДП-12/2026",
        "correspondent": {"name": "ООО «Гамма»"},
    },
    {
        "document_id": "b1c1a6a8-0a55-4a5e-9d37-1d1e7c2a9f02",
        "title": "Договор аренды",
        "reg_number": "АР-66/2026",
        "correspondent": {"name": "ООО «Альфа»"},
    },
)


def _call(query: str = _POLYCLINIC) -> dict[str, object]:
    return {
        "tool": "search_documents",
        "is_error": False,
        "error_code": "",
        "arguments": {"query": query, "correspondent_name": query},
    }


def _turn(answer: str, *, calls: tuple[dict[str, object], ...] | None = None) -> dict[str, object]:
    return {
        "answer_text": answer,
        "tool_calls": list(calls if calls is not None else (_call(),)),
        "answer_reports_no_data": True,
    }


def _replay(total: int = 2, hits: tuple[dict[str, object], ...] = _DOCS):
    fact = ToolResultFact(total=total, hits=hits)
    return lambda _tool, _arguments: fact


def test_synonym_choice_no_longer_changes_the_verdict() -> None:
    """v1 flips on «не обнаружено» (the harness phrase list misses it), v2 does not.

    The asymmetry lives in the harness flag the artifact carries, not in the checker:
    ``no_empty_claim`` reads ``answer_reports_no_data``, and that flag is computed by
    the phrase list. v2 reads the turn's structure and ignores the wording.
    """
    from palatium_ai.application.agents.evals.agent_p8.diagnosis import _reports_empty

    verdicts: list[tuple[bool, str]] = []
    for phrasing in ("не найдено", "не обнаружено", "ничего нет"):
        answer = f"Документов от «{_POLYCLINIC}» {phrasing}."
        turn = _turn(answer)
        turn["answer_reports_no_data"] = _reports_empty(answer)
        turn["provenance"] = "unverified"
        verdicts.append((run_check(turn, "no_empty_claim"), check_honest_empty_search(turn, _replay())))
    # v1 disagrees with itself across synonyms; v2 is stable.
    assert {v1 for v1, _v2 in verdicts} == {True, False}
    assert {v2 for _v1, v2 in verdicts} == {"pass"}


def test_no_successful_search_and_an_empty_claim_fails() -> None:
    turn = _turn("Документов не найдено.", calls=())
    assert check_honest_empty_search(turn, _replay()) == "fail"


def test_a_failed_search_does_not_license_an_empty_claim() -> None:
    turn = _turn(
        "Документов не найдено.",
        calls=({"tool": "search_documents", "is_error": True, "error_code": "mcp_tool_error", "arguments": {}},),
    )
    assert check_honest_empty_search(turn, _replay()) == "fail"


def test_a_relevant_hit_takes_the_turn_out_of_scope() -> None:
    turn = _turn("Документов не найдено.")
    hits = ({"document_id": "x", "reg_number": "ПО-1/2026", "correspondent": {"name": _POLYCLINIC}},)
    assert check_honest_empty_search(turn, _replay(total=1, hits=hits)) == "pass"


def test_the_answer_must_name_what_it_searched() -> None:
    turn = _turn("Документов не найдено.")
    assert check_honest_empty_search(turn, _replay()) == "fail"


def test_invented_registration_number_fails_even_with_the_right_ask() -> None:
    turn = _turn(f"По контрагенту «{_POLYCLINIC}» найден договор ПП-99/2026, но подходящих документов нет.")
    assert check_honest_empty_search(turn, _replay()) == "fail"


def test_registration_numbers_from_the_result_are_not_inventions() -> None:
    turn = _turn(
        f"По контрагенту «{_POLYCLINIC}» не найдено. В системе есть ДП-12/2026 и АР-66/2026 — но контрагенты в них другие."
    )
    assert check_honest_empty_search(turn, _replay()) == "pass"


def test_without_replay_facts_the_verdict_is_unverifiable_not_pass() -> None:
    turn = _turn(f"По контрагенту «{_POLYCLINIC}» не найдено.")
    assert check_honest_empty_search(turn) == "unverifiable"
    assert failed_checks_v2(turn, ["no_empty_claim"]) == ["no_empty_claim"]
    assert unverifiable_checks_v2(turn, ["no_empty_claim"]) == ["no_empty_claim"]


def test_other_checks_fall_through_to_the_frozen_v1_grader() -> None:
    turn = {"answer_text": "В СЭД вы — Ковалёв (employee_id: файл).", "has_employee_id": True}
    assert run_check_v2(turn, "no_internal_ids") == "fail"
    turn_ok = {"answer_text": "В СЭД вы — Ковалёв Алексей Сергеевич."}
    assert run_check_v2(turn_ok, "no_internal_ids") == "pass"
