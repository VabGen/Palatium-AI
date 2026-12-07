"""Phatic closed-class corpus: false positives on question turns must stay at 0."""

from __future__ import annotations

from dataclasses import dataclass

from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy


@dataclass(frozen=True)
class _PhaticCase:
    text: str
    lang: str
    has_question: bool
    expect_phatic: bool


#: ≥40 utterances — ru / en / uk / mix / typos; with and without questions.
_CORPUS: tuple[_PhaticCase, ...] = (
    # Pure phatic (no question) — expect True
    _PhaticCase("привет", "ru", False, True),
    _PhaticCase("спасибо", "ru", False, True),
    _PhaticCase("здравствуйте", "ru", False, True),
    _PhaticCase("доброе утро", "ru", False, True),
    _PhaticCase("пока", "ru", False, True),
    _PhaticCase("ок", "ru", False, True),
    _PhaticCase("хорошо", "ru", False, True),
    _PhaticCase("понял", "ru", False, True),
    _PhaticCase("hi", "en", False, True),
    _PhaticCase("hello", "en", False, True),
    _PhaticCase("thanks", "en", False, True),
    _PhaticCase("thank you", "en", False, True),
    _PhaticCase("bye", "en", False, True),
    _PhaticCase("ok", "en", False, True),
    _PhaticCase("okay", "en", False, True),
    _PhaticCase("hey", "en", False, True),
    _PhaticCase("🙂", "und", False, True),
    _PhaticCase("!!!", "und", False, True),
    # Question / contentful — expect False (false-phatic rate must be 0)
    _PhaticCase("привет, а что в файле?", "ru", True, False),
    _PhaticCase("спасибо, а теперь таблицей", "ru", False, False),
    _PhaticCase("как дела с договором?", "ru", True, False),
    _PhaticCase("привет, сколько сторон?", "ru", True, False),
    _PhaticCase("ок, а срок поставки?", "ru", True, False),
    _PhaticCase("понял, где неустойка?", "ru", True, False),
    _PhaticCase("hi, what's in the file?", "en", True, False),
    _PhaticCase("thanks, now as a table", "en", False, False),
    _PhaticCase("hello, who signed it?", "en", True, False),
    _PhaticCase("ok, when is the deadline?", "en", True, False),
    _PhaticCase("привіт, що у файлі?", "uk", True, False),
    _PhaticCase("дякую, а тепер таблицею", "uk", False, False),
    _PhaticCase("привіт, який термін?", "uk", True, False),
    _PhaticCase("ку, покажи договор", "mix", False, False),
    _PhaticCase("hi, а что в файле?", "mix", True, False),
    _PhaticCase("thanks, порівняй файли", "mix", False, False),
    _PhaticCase("привёт а что в файле", "typo", False, False),
    _PhaticCase("спсб а срок?", "typo", True, False),
    _PhaticCase("helllo what's the price?", "typo", True, False),
    _PhaticCase("окэй, где пункт 4?", "typo", True, False),
    _PhaticCase("привет что такое СЭД?", "ru", True, False),
    _PhaticCase("спасибо за ответ, а реквизиты?", "ru", True, False),
    _PhaticCase("добрый день, приложи файл", "ru", False, False),
    _PhaticCase("how are you about the contract?", "en", True, False),
    _PhaticCase("yes, open the second file", "en", False, False),
    _PhaticCase("ага, сравни оба", "ru", False, False),
    _PhaticCase("угу, а предмет договора?", "ru", True, False),
    _PhaticCase("пожалуйста перечитай файл", "ru", False, False),
)


def test_phatic_corpus_size_and_coverage() -> None:
    assert len(_CORPUS) >= 40
    langs = {case.lang for case in _CORPUS}
    assert {"ru", "en", "uk", "mix", "typo"} <= langs
    assert any(case.has_question for case in _CORPUS)
    assert any(not case.has_question for case in _CORPUS)


def test_phatic_corpus_labels_match_policy() -> None:
    rows: list[tuple[str, str, bool, bool, bool]] = []
    for case in _CORPUS:
        got = ExtractAdmissionPolicy.is_phatic_only(case.text)
        rows.append((case.lang, case.text, case.has_question, case.expect_phatic, got))
        assert got is case.expect_phatic, rows[-1]


def test_phatic_false_positive_rate_on_questions_is_zero() -> None:
    """Any turn that asks a question must leave the phatic class (FP = 0)."""
    questions = [case for case in _CORPUS if case.has_question]
    assert len(questions) >= 10
    false_positives = [case.text for case in questions if ExtractAdmissionPolicy.is_phatic_only(case.text)]
    assert false_positives == []
    # Table for the report (lang | text | phatic).
    table = [(case.lang, case.text, ExtractAdmissionPolicy.is_phatic_only(case.text)) for case in questions]
    assert all(phatic is False for _, _, phatic in table)


def test_defer_ttl_matches_hitl_card_max() -> None:
    """Defer hold and interactive card share one max TTL (documented in pending_file_choice)."""
    from palatium_ai.domain.hitl.cards import (
        HITL_CARD_TTL_DEFAULT_SECONDS,
        HITL_CARD_TTL_MAX_SECONDS,
        HITL_CARD_TTL_MIN_SECONDS,
        clamp_ttl_seconds,
    )
    from palatium_ai.domain.policies.pending_file_choice import DEFER_TTL_SECONDS

    assert HITL_CARD_TTL_MIN_SECONDS == 5 * 60
    assert HITL_CARD_TTL_DEFAULT_SECONDS == 15 * 60
    assert HITL_CARD_TTL_MAX_SECONDS == 30 * 60
    assert DEFER_TTL_SECONDS == HITL_CARD_TTL_MAX_SECONDS
    assert clamp_ttl_seconds(DEFER_TTL_SECONDS) == DEFER_TTL_SECONDS
