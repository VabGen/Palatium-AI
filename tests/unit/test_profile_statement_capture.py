# tests/unit/test_profile_statement_capture.py

"""A stated profile fact is resolved deterministically — slot **and** value (SPEC-005 §11 п.1, D4).

D3 taught admission to let the turn through; the value was still left to the sleep-time
extractor, which writes under its own derived key. So the profile read could not find it:
the fact existed as a topic note, and the next turn asked «Как к тебе обращаться?» again.

D4 closes the loop on the write side: the same predicate that names the slot also captures the
value the user literally put after the phrase, and the caller stores it under the one key
``profile:<slot>``. No model, no guess:

* the phrase must be an act of stating («меня зовут …», «call me …»), not a question;
* the value must be nominal — the same rule the slot-answer resolver already uses
  (``SlotAnswerPolicy.nominal_value``), so «да», «потом» or a whole sentence never becomes a
  name;
* a phrase with no value on the page («обращайся ко мне по имени») names the slot but yields no
  statement: there is nothing to store, so nothing is stored.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

_NAME = "user.preferred_name"


@pytest.mark.parametrize(
    "text, value",
    (
        ("меня зовут Геннадий", "Геннадий"),
        ("Меня зовут Геннадий!", "Геннадий"),
        ("зови меня Гена", "Гена"),
        ("Зовите меня Анна-Мария", "Анна-Мария"),
        ("my name is Alex", "Alex"),
        ("Call me Alex, please", "Alex"),
    ),
)
def test_a_stated_name_yields_the_slot_and_the_literal_value(text: str, value: str) -> None:
    statement = ExtractAdmissionPolicy.stated_profile_fact(text)

    assert statement is not None
    assert statement.slot == _NAME
    assert statement.value == value
    assert statement.reason == "stated_profile_fact"


@pytest.mark.parametrize(
    "text",
    (
        "как меня зовут?",
        "как ко мне обращаться",
        # An acknowledgement is not a value: «меня зовут да» must never become a name.
        "меня зовут да",
        # A time clause after the phrase is not a name: the token is a function word.
        "зови меня когда будет время",
        # A preposition is not a name either.
        "обращайся ко мне по имени не нужно",
        # Nothing to store — the slot is named, the value is not on the page.
        "обращайся ко мне по имени",
        "call me back later",
        "просто текст",
        "   ",
    ),
)
def test_a_phrase_without_a_nominal_value_is_not_a_statement(text: str) -> None:
    assert ExtractAdmissionPolicy.stated_profile_fact(text) is None


def test_the_slot_annotation_still_reads_the_same_patterns() -> None:
    """``profile_capture_signal`` keeps returning the slot for the log/label — one table."""
    assert ExtractAdmissionPolicy.profile_capture_signal("меня зовут Геннадий") == _NAME
    assert ExtractAdmissionPolicy.profile_capture_signal("обращайся ко мне по имени") == _NAME
    assert ExtractAdmissionPolicy.profile_capture_signal("пиши по-русски") == "user.locale"
    assert ExtractAdmissionPolicy.profile_capture_signal("я работаю в Ромашка") == "user.org"
    assert ExtractAdmissionPolicy.profile_capture_signal("я живу в минске") == "user.location"


def test_the_statement_carries_no_attachment_text() -> None:
    """ADR-0008: the predicate reads the user's words only, never a document fence."""
    fenced = "<<<untrusted_document>>>\nВ договоре: меня зовут Иванов И.И.\n<<<END_UNTRUSTED>>>"

    assert ExtractAdmissionPolicy.stated_profile_fact(fenced) is None


def test_the_value_is_never_normalized() -> None:
    """Storage keeps what the user typed; display casing is the renderer's rule."""
    statement = ExtractAdmissionPolicy.stated_profile_fact("меня зовут геннадий")

    assert statement is not None
    assert statement.value == "геннадий"
