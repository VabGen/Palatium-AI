# tests/unit/test_repeat_guard.py

"""X3/Task 2 + S2: the answer digest and the fuse over (ask, answer) pairs of the thread."""

from __future__ import annotations

from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.repeat import RepeatGuard, answer_hash, fingerprint_answer, normalize_answer


def test_the_hash_ignores_whitespace_and_case_but_not_wording() -> None:
    assert answer_hash("Тебя зовут  Гена.") == answer_hash("тебя зовут гена.")
    assert answer_hash("Тебя зовут Гена.") != answer_hash("Тебя зовут Геннадий.")


def test_normalization_collapses_layout_only() -> None:
    assert normalize_answer("  a \n b\t") == "a b"


def test_a_first_answer_is_not_a_repeat() -> None:
    fingerprint = fingerprint_answer(
        text="Тебя зовут Гена.",
        prior_turns=(("как меня зовут?", "Как к тебе обращаться?"),),
    )

    assert fingerprint.identical_streak == 1
    assert fingerprint.same_ask_repeats == 0
    assert fingerprint.repeated is False


def test_a_series_counts_the_identical_tail() -> None:
    fingerprint = fingerprint_answer(
        text="Тебя зовут Гена.",
        prior_turns=(
            ("привет", "Привет!"),
            ("как меня зовут?", "Тебя зовут Гена."),
            ("как меня зовут?", "Тебя зовут Гена."),
        ),
    )

    assert fingerprint.identical_streak == 3


def test_three_identical_answers_to_the_same_ask_are_blocked() -> None:
    """The DoD: three «гена» in a row must not leave three identical answers."""
    previous_answer = "Тебя зовут Гена."

    verdict = RepeatGuard.evaluate(
        answer_text=previous_answer,
        user_text="гена",
        prior_turns=(("гена", previous_answer),),  # the ask that produced the previous answer
    )

    assert verdict.blocked is True
    assert verdict.reason == "identical_answer_same_ask"
    assert verdict.fingerprint.identical_streak == 2
    assert verdict.fingerprint.same_ask_repeats == 1


def test_the_admission_between_two_identical_cards_does_not_reset_the_fuse() -> None:
    """S2: «card → admission → card» must stay blocked, not oscillate forever.

    The admission is a different text, so the old neighbour comparison saw a fresh answer and
    let the card out again. The pair count still holds the first card in the window.
    """
    ask = "гена"
    card = "Здравствуйте! Чем помочь?"
    admission = "Я повторяю тот же ответ на тот же запрос — это сбой с моей стороны."

    verdict = RepeatGuard.evaluate(
        answer_text=card,
        user_text=ask,
        prior_turns=((ask, card), (ask, admission)),
    )

    assert verdict.blocked is True
    assert verdict.fingerprint.identical_streak == 1, "not adjacent — that is exactly the gap"
    assert verdict.fingerprint.same_ask_repeats == 1
    assert verdict.fingerprint.same_input is True


def test_a_repeated_admission_is_reported_as_the_same_failure_not_suppressed_away() -> None:
    """The admission is the failure report, not a content answer.

    If it ever repeats, the fuse still says "not advancing" — and replacing it with itself is
    idempotent, so no second, different announcement is invented for the same non-advance.
    """
    ask = "гена"
    card = "Здравствуйте! Чем помочь?"
    admission = "Я повторяю тот же ответ на тот же запрос — это сбой с моей стороны."

    first = RepeatGuard.evaluate(
        answer_text=card,
        user_text=ask,
        prior_turns=((ask, card),),
    )
    second = RepeatGuard.evaluate(
        answer_text=admission,
        user_text=ask,
        prior_turns=((ask, card), (ask, admission)),
    )

    assert first.blocked is True
    assert second.blocked is True


def test_an_answer_that_advances_leaves_the_blocked_set() -> None:
    """State advancing changes the answer, and a new answer is not suppressed."""
    verdict = RepeatGuard.evaluate(
        answer_text="Тебя зовут Гена.",
        user_text="гена",
        prior_turns=(("гена", "Как к тебе обращаться? Как мне тебя называть?"),),
    )

    assert verdict.blocked is False
    assert verdict.reason == "first_answer"


def test_the_same_fact_answering_a_different_ask_is_not_a_repeat() -> None:
    verdict = RepeatGuard.evaluate(
        answer_text="Тебя зовут Гена.",
        user_text="как ко мне обращаться?",
        prior_turns=(("как меня зовут?", "Тебя зовут Гена."),),
    )

    assert verdict.blocked is False
    assert verdict.reason == "different_ask"


def test_an_empty_thread_never_blocks() -> None:
    verdict = RepeatGuard.evaluate(answer_text="", user_text="гена")

    assert verdict.blocked is False
    assert verdict.reason == "first_answer"


def test_the_window_pairs_each_answer_with_the_ask_that_produced_it() -> None:
    """The fuse reads pairs, so the window must pair positionally (an admission included)."""
    window = DialogTurnWindow(
        thread_id="thread-pairs",
        turns=(
            DialogTurn(thread_id="thread-pairs", role="assistant", content="orphan"),
            DialogTurn(thread_id="thread-pairs", role="user", content="гена"),
            DialogTurn(thread_id="thread-pairs", role="assistant", content="card"),
            DialogTurn(thread_id="thread-pairs", role="user", content="гена"),
            DialogTurn(thread_id="thread-pairs", role="assistant", content="admission"),
        ),
    )

    assert window.answer_pairs() == (("", "orphan"), ("гена", "card"), ("гена", "admission"))


def test_a_stored_fact_asked_twice_is_not_a_fault() -> None:
    """A read of stored state cannot malfunction: the same truth twice is the answer.

    The fuse reports *our* failure to advance; a profile fact has no such failure. Blocking it
    would tell the user «это сбой с моей стороны» about a correct answer, and replace a true
    fact with a false admission.
    """
    verdict = RepeatGuard.evaluate(
        answer_text="Тебя зовут Гена.",
        user_text="как меня зовут?",
        prior_turns=(("как меня зовут?", "Тебя зовут Гена."),),
        idempotent_state_answer=True,
    )

    assert verdict.blocked is False
    assert verdict.reason == "idempotent_state_answer"
    assert verdict.fingerprint.same_ask_repeats == 1, "the repeat is still measured, just not blamed"


def test_the_exemption_does_not_touch_a_composed_answer() -> None:
    """Default is blame: only the policy table may exempt a row, never the caller's mood."""
    verdict = RepeatGuard.evaluate(
        answer_text="Тебя зовут Гена.",
        user_text="как меня зовут?",
        prior_turns=(("как меня зовут?", "Тебя зовут Гена."),),
    )

    assert verdict.blocked is True
    assert verdict.reason == "identical_answer_same_ask"


def test_a_composed_answer_is_kept_and_the_repeat_is_still_measured() -> None:
    """An authored repeat is not a stuck renderer: the answer is already on screen.

    Replacing it with the admission is a post-stream swap of a real answer (live
    2026-11-25). The class the fuse was built for — cards, shipped copy, error lines —
    is untouched: ``composed_answer`` defaults to false and the policy table still
    cannot exempt itself.
    """
    verdict = RepeatGuard.evaluate(
        answer_text="Тебя зовут Гена.",
        user_text="как меня зовут?",
        prior_turns=(("как меня зовут?", "Тебя зовут Гена."),),
        composed_answer=True,
    )

    assert verdict.blocked is False
    assert verdict.reason == "composed_answer"
    assert verdict.fingerprint.same_ask_repeats == 1, "the repeat is still measured"
