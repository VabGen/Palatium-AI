# tests/unit/test_scenario_liveness_checks.py

"""Measurable "is the reply alive" properties for spoken scenario turns.

Replaces a `must_not_contain` phrase blacklist: every check here answers a question with a
fact the runner already holds (the answer text, the thread's earlier answers, the server's
`phatic_opening`), and none of them calls a model. `related_to_utterance` is warn-only on
purpose — lexical overlap is a floor, not a judgement of quality.
"""

from __future__ import annotations

import importlib.util
import sys

from types import ModuleType

from tests.support.invariants import REPO_ROOT

_CHECKS_PATH = REPO_ROOT / "scripts" / "scenario_checks.py"
_OBSERVE_PATH = REPO_ROOT / "scripts" / "scenario_observe.py"
_SCHEMA_PATH = REPO_ROOT / "scripts" / "scenario_schema.py"


def _load(path: object, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None, f"cannot load {path}"
    assert spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


checks = _load(_CHECKS_PATH, "scenario_checks")
observe = _load(_OBSERVE_PATH, "scenario_observe")
schema = _load(_SCHEMA_PATH, "scenario_schema")


def _observation(*, answer: str, phatic: str | None = "opening", user: str = "привет") -> object:
    return observe.TurnObservation(
        scenario_id="social-liveness",
        turn_index=1,
        task_id="t-1",
        thread_id="th-1",
        user_text=user,
        answer_text=answer,
        output=None,
        status="success",
        confidence=1.0,
        requires_review=False,
        state=observe.TurnStateView(
            kind="social_conversation",
            continuation_kind=None,
            requires_review=False,
            budget_exhausted=None,
            phatic_opening=phatic,
        ),
        hops=None,
    )


def test_a_closing_help_offer_fails() -> None:
    for answer in (
        "Привет! Чем могу помочь?",
        "Привет! Чем помочь?",
        "Привет, Гена! Настроение отличное. Чем могу помочь?",
    ):
        result = checks.check_service_offer_tail(answer)
        assert result.outcome == "fail", answer


def test_a_closing_question_that_is_not_an_offer_passes() -> None:
    for answer in (
        "Привет! Как дела?",
        "Привет! Рад тебя видеть. Что читаешь?",
        "Настроение отличное, спасибо.",
    ):
        result = checks.check_service_offer_tail(answer)
        assert result.outcome == "pass", answer


def test_an_answer_cannot_reopen_a_thread_that_already_has_one() -> None:
    prior = ("Привет! Чем помочь?",)
    reopened = _observation(answer="Привет! Настроение отличное.", phatic="prior")
    result = checks.check_phatic_continuation(reopened, prior)
    assert result.outcome == "fail"
    assert "turn 1" in result.detail


def test_an_answer_that_continues_the_thread_passes() -> None:
    prior = ("Привет! Чем помочь?",)
    continued = _observation(answer="Настроение отличное, спасибо.", phatic="prior")
    assert checks.check_phatic_continuation(continued, prior).outcome == "pass"


def test_state_must_record_that_the_thread_is_open() -> None:
    """The fact comes from state: a wrong/absent flag is red, not silently ignored."""
    wrong = _observation(answer="Настроение отличное.", phatic="opening")
    result = checks.check_phatic_continuation(wrong, ("Привет!",))
    assert result.outcome == "fail"
    assert "state says" in result.detail

    missing = _observation(answer="Настроение отличное.", phatic=None)
    assert checks.check_phatic_continuation(missing, ("Привет!",)).outcome == "fail"


def test_the_first_answer_of_a_thread_is_labelled_opening() -> None:
    first = _observation(answer="Привет! Как дела?", phatic="opening")
    assert checks.check_phatic_continuation(first, ()).outcome == "pass"


def test_relatedness_is_report_only() -> None:
    assert checks.check_related_to_utterance("Настроение отличное.", "как настроение?").outcome == "pass"
    assert checks.check_related_to_utterance("Спасибо, всё хорошо.", "как настроение?").outcome == "warn"
    # No content word at all: the input is too weak to judge, which is a warn, never a fail.
    assert checks.check_related_to_utterance("Привет!", "ок").outcome == "warn"
    # A bare greeting and a greeting back do share the topic word.
    assert checks.check_related_to_utterance("Привет!", "привет").outcome == "pass"


def test_diversity_reports_insufficient_data_below_the_sample_size() -> None:
    same = ("Привет! Чем помочь?",) * 14
    summary = checks.check_closing_diversity(same)
    assert summary.outcome == "warn"
    assert "insufficient data" in summary.detail


def test_identical_endings_fail_at_sample_size() -> None:
    same = ("Привет! Чем помочь?",) * 15
    summary = checks.check_closing_diversity(same)
    assert summary.outcome == "fail"
    assert summary.distinct_closings == 1


def test_varied_endings_pass() -> None:
    answers = tuple(f"Ответ номер {index}." for index in range(15))
    summary = checks.check_closing_diversity(answers)
    assert summary.outcome == "pass"
    assert summary.distinct_closings == 15


def test_a_spoken_turn_runs_the_three_liveness_checks() -> None:
    observation = _observation(answer="Привет! Как дела?", phatic="opening")
    verdict = checks.check_turn(observation, schema.ExpectedTurn(spoken=True), seeded_profile={})
    names = {check.name for check in verdict.checks}
    expected = frozenset(("no_service_offer_tail", "phatic_continuation", "related_to_utterance"))
    assert expected <= names
