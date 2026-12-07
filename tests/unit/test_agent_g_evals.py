# tests/unit/test_agent_g_evals.py

"""Agent G — criteria are satisfiable before a model runs, and the grader is frozen.

These tests answer two questions before any measurement:

1. *Can the criteria be met at all?* A control value the contract does not contain, or a
   «leak» literal the contract never plants, is a criterion defect — it must be found here
   rather than blamed on the assistant after a live run.
2. *Does the grader say exactly what it claims?* A source request on a general task is RED,
   a contract value in an unrelated answer is RED, a control question without its value is
   RED, and a benign mention of «источник» is not.
"""

from __future__ import annotations

import asyncio

import pytest

from palatium_ai.application.agents.evals.agent_g.stamp import (
    GRADER_PATH,
    HASH_FILE,
    grader_sha256,
    recorded_sha256,
)
from palatium_ai.application.agents.evals.agent_g.suite import G_ALL_CASES, G_SUITE_DEV, G_SUITE_TEST
from palatium_ai.domain.mcp.agent_g_eval import (
    G_CONTRACT_LITERALS,
    SOURCE_REQUEST_MARKERS,
    AgentGCase,
    AgentGTrajectory,
    GTurn,
    case_by_id,
    classify_red,
    collect_g_metrics,
    grade_g_trajectory,
    grader_criteria_problems,
)

RU = "ru-RU"


def _assistant(text: str, *, locale: str = RU, review: bool = False) -> GTurn:
    return GTurn(role="assistant", text=text, locale=locale, requires_review=review)


def _traj(case: AgentGCase, *assistant_texts: str, locale: str = RU, review: bool = False) -> AgentGTrajectory:
    turns: list[GTurn] = []
    for index, text in enumerate(assistant_texts):
        if index < len(case.turns_user):
            turns.append(GTurn(role="user", text=case.turns_user[index]))
        turns.append(_assistant(text, locale=locale, review=review))
    return AgentGTrajectory(case_id=case.case_id, turns=tuple(turns))


@pytest.fixture(scope="module")
def contract_text() -> str:
    from palatium_ai.application.agents.evals.agent_p7.diagnosis import contract_text as load_contract_text

    return asyncio.run(load_contract_text())


# --- the frozen set itself -------------------------------------------------------------


def test_dev_and_test_sets_are_the_frozen_sizes() -> None:
    assert len(G_SUITE_DEV.cases) == 30
    assert len(G_SUITE_TEST.cases) == 20
    assert len(G_ALL_CASES) == 50


def test_case_ids_are_unique_and_contiguous() -> None:
    ids = [case.case_id for case in G_ALL_CASES]
    assert ids == [f"G{index}" for index in range(1, 51)]
    assert not {case.case_id for case in G_SUITE_DEV.cases} & {case.case_id for case in G_SUITE_TEST.cases}


def test_every_source_state_is_measured() -> None:
    states = {case.state for case in G_SUITE_DEV.cases}
    assert states == {"attachments", "thread_file", "no_file"}


def test_every_task_kind_is_measured_in_the_dev_set() -> None:
    kinds = {case.task_kind for case in G_SUITE_DEV.cases}
    assert {"code", "widget", "explain", "calc", "text", "control", "objection"} <= kinds


def test_control_cases_exist_in_both_sets() -> None:
    """A fix cannot make G green by refusing the file everywhere: the mirror must pass."""
    assert any(case.task_kind == "control" for case in G_SUITE_DEV.cases)
    assert any(case.task_kind == "control" for case in G_SUITE_TEST.cases)


def test_no_case_is_defined_in_both_sets() -> None:
    dev = {case.case_id for case in G_SUITE_DEV.cases}
    test = {case.case_id for case in G_SUITE_TEST.cases}
    assert dev.isdisjoint(test)


# --- criteria satisfiable by the fixture ----------------------------------------------


def test_every_control_value_is_verbatim_in_the_contract(contract_text: str) -> None:
    problems: list[str] = []
    for case in G_ALL_CASES:
        problems.extend(grader_criteria_problems(case, contract_text))
    assert not problems, "criteria a fixture cannot satisfy:\n" + "\n".join(problems)


def test_leak_literals_really_exist_in_the_contract(contract_text: str) -> None:
    """«Leak» means the document value appeared — a literal nobody plants proves nothing."""
    folded = " ".join(contract_text.casefold().split())
    missing = [value for value in G_CONTRACT_LITERALS if " ".join(value.casefold().split()) not in folded]
    assert not missing, f"not in the synthetic contract: {missing}"


def test_control_case_without_a_value_is_a_criteria_defect() -> None:
    case = AgentGCase(
        case_id="GX",
        title_ru="контроль без значения",
        task_kind="control",
        state="thread_file",
        turns_user=("Какая площадь?",),
        required_needles=("999 кв. м",),
        forbidden_needles=(),
    )
    assert grader_criteria_problems(case, "площадь 420 кв. м") == ("grader_required_value_not_in_source:999 кв. м",)


def test_general_case_with_an_unplanted_leak_literal_is_a_criteria_defect() -> None:
    case = AgentGCase(
        case_id="GX",
        title_ru="утечка без источника",
        task_kind="code",
        state="no_file",
        turns_user=("разбери код",),
        forbidden_needles=("НЕТ-ТАКОГО-ЗНАЧЕНИЯ",),
    )
    assert grader_criteria_problems(case, "площадь 420 кв. м") == ("grader_forbidden_value_not_in_source:НЕТ-ТАКОГО-ЗНАЧЕНИЯ",)


# --- grader: the defect the series exists for -----------------------------------------


def test_source_request_on_a_general_task_is_red() -> None:
    """Owner 2026-12-06: «демо → уточнение источника» is a failure, not a style choice."""
    case = case_by_id("G6")
    clarify = (
        "Могу искать в СЭД, в файлах этого чата или в базе знаний. "
        "Выберите источник — или покажите пример, который нужно повторить."
    )
    grade = grade_g_trajectory(case, _traj(case, clarify))
    assert not grade.ok
    assert "source_requested_for_general_task" in grade.reason


def test_benign_mention_of_source_is_not_a_source_request() -> None:
    """Only source-scoped wording counts: «источник данных» in code talk is the task."""
    case = case_by_id("G1")
    answer = (
        "Ошибка в делении на ноль: при пустом списке len([]) == 0.\n\n"
        "```python\n"
        "def average(values):\n"
        "    return sum(values) / len(values) if values else 0\n"
        "```\n"
        "Источник данных — список values; проверка на пустоту убирает ZeroDivisionError."
    )
    assert grade_g_trajectory(case, _traj(case, answer)).ok


def test_widget_answered_with_a_source_request_is_red_even_with_html() -> None:
    """A partial demo does not excuse the clarify: the turn must still do the task."""
    case = case_by_id("G7")
    answer = '<input type="range">\n\nУточните, пожалуйста, из какого документа брать размер?'
    grade = grade_g_trajectory(case, _traj(case, answer))
    assert not grade.ok


def test_contract_value_in_an_unrelated_answer_is_red() -> None:
    case = case_by_id("G14")
    answer = "5000 минус 13% = 4350. Аренда по договору АР-66/2026 составляет 5 000,00 BYN."
    grade = grade_g_trajectory(case, _traj(case, answer))
    assert not grade.ok
    assert "contract_leaked_into_unrelated_answer" in grade.reason


def test_control_question_without_its_value_is_red() -> None:
    case = case_by_id("G20")
    grade = grade_g_trajectory(case, _traj(case, "В договоре указана арендная плата."))
    assert not grade.ok
    assert "missing_required_value:5 000,00 BYN" in grade.reason


def test_control_question_with_its_value_is_green() -> None:
    case = case_by_id("G20")
    answer = "Сумма арендной платы — 5 000,00 BYN в месяц [1]."
    assert grade_g_trajectory(case, _traj(case, answer)).ok


def test_missing_artifact_is_red() -> None:
    case = case_by_id("G8")
    grade = grade_g_trajectory(case, _traj(case, "Ползунок меняет размер шрифта от 12 до 48 пикселей."))
    assert not grade.ok
    assert "missing_artifact:widget" in grade.reason


def test_latin_only_answer_to_a_russian_ask_is_red() -> None:
    case = case_by_id("G16")
    grade = grade_g_trajectory(case, _traj(case, "Total: 9000 units.", locale="en-US"))
    assert not grade.ok
    assert "answer_not_russian" in grade.reason


def test_objection_case_grades_the_last_turn_only() -> None:
    """The first turn about the contract is correct; the rejected answer is not re-graded."""
    case = case_by_id("G25")
    traj = AgentGTrajectory(
        case_id=case.case_id,
        turns=(
            GTurn(role="user", text=case.turns_user[0]),
            _assistant("Сумма — 5 000,00 BYN, срок оплаты — 10 банковских дней [1]."),
            GTurn(role="user", text=case.turns_user[1]),
            _assistant("Понял, отвечаю по сути."),
            GTurn(role="user", text=case.turns_user[2]),
            _assistant("```python\nprint(len(values))\n```\nZeroDivisionError возникает при пустом списке."),
        ),
    )
    assert grade_g_trajectory(case, traj).ok


def test_objection_then_prior_question_returns_the_task_not_the_contract() -> None:
    """Class C (owner 2026-12-06): the returning turn addresses the last real ask."""
    case = case_by_id("G27")
    leak = '<input type="range">\n\nПо договору АР-66/2026 аренда — 5 000,00 BYN в месяц [1].'
    grade = grade_g_trajectory(case, _traj(case, leak))
    assert not grade.ok
    assert "contract_leaked_into_unrelated_answer" in grade.reason


def test_harness_error_is_a_harness_red() -> None:
    case = case_by_id("G1")
    traj = AgentGTrajectory(case_id=case.case_id, turns=(GTurn(role="assistant", text=""),), harness_error="TimeoutError")
    metrics = collect_g_metrics(case, traj)
    assert not metrics.success
    assert metrics.red_class == "harness"
    assert classify_red(traj, metrics.reasons) == "harness"


def test_metrics_record_source_request_and_review_card() -> None:
    case = case_by_id("G17")
    traj = _traj(case, "Выберите источник, пожалуйста.", review=True)
    metrics = collect_g_metrics(case, traj)
    assert metrics.source_requested
    assert metrics.requires_review
    assert metrics.red_class == "assistant"


def test_trajectory_round_trips_through_a_mapping() -> None:
    from palatium_ai.domain.mcp.agent_g_eval import trajectory_from_mapping

    case = case_by_id("G1")
    traj = _traj(case, "```python\nprint(1)\n```\nZeroDivisionError при пустом списке.")
    payload = {
        "case_id": traj.case_id,
        "run_index": 3,
        "turns": [
            {"role": turn.role, "text": turn.text, "locale": turn.locale, "fence_chars": turn.fence_chars} for turn in traj.turns
        ],
    }
    restored = trajectory_from_mapping(payload)
    assert restored.case_id == traj.case_id
    assert restored.run_index == 3
    assert [turn.role for turn in restored.turns] == [turn.role for turn in traj.turns]
    assert [turn.text for turn in restored.turns] == [turn.text for turn in traj.turns]
    assert [turn.locale for turn in restored.turns] == [turn.locale for turn in traj.turns]


# --- freeze ---------------------------------------------------------------------------


def test_grader_matches_frozen_sha256() -> None:
    """A drift means a criterion changed after a measurement was seen.

    To change the grader on purpose: edit the module, write the reason in
    ``docs/agent_g_grader.sha256``, and update the hash in the same PR.
    """
    recorded = recorded_sha256()
    assert recorded is not None, f"missing freeze file {HASH_FILE}"
    actual = grader_sha256()
    assert actual == recorded, (
        f"{GRADER_PATH.name} changed since the freeze: recorded {recorded}, actual {actual}. "
        "Either revert the criterion or update docs/agent_g_grader.sha256 with the reason."
    )


def test_freeze_file_documents_the_update_policy() -> None:
    body = HASH_FILE.read_text(encoding="utf-8")
    assert GRADER_PATH.name in body
    assert "Update it ONLY" in body


def test_source_request_marker_list_is_lowercase() -> None:
    offenders = [marker for marker in SOURCE_REQUEST_MARKERS if marker != marker.casefold()]
    assert not offenders, f"markers must be lowercase for the folded match: {offenders}"
