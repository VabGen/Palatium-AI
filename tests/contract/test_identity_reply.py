"""SPEC-005 contract: identity and repair replies are rendered from the profile, never persona.

The production defect was "Меня зовут Palatium AI" in answer to "как меня зовут?". The
invariant test pins the module contract; this file pins what the user actually reads:
a verified name is stated, an inferred one is only asked about, an empty profile asks
once, and the name is never transliterated or replaced with the product's own name.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.i18n import resolve_language
from palatium_ai.application.services.identity_reply import (
    render_identity_answer,
    render_identity_reply,
    repair_after_correction,
)
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, ProfileProjection, project_profile
from palatium_ai.domain.policies.dialog_correction import CorrectionSignal

_USER = "user-1"
_PERSONA = "Palatium AI"
#: Latin spelling of the Cyrillic name: the log showed the model transliterating it.
_TRANSLITERATION = "Gennady"


def _projection(*rows: dict[str, object]) -> ProfileProjection:
    entries = [
        {
            "_entry_key": f"add-{index}",
            "text": "Обращаться по имени",
            "kind": "preference",
            "user_id": _USER,
            "origin": "user_hitl",
            "trust": "verified",
            "confidence": 1.0,
            **row,
        }
        for index, row in enumerate(rows)
    ]
    return project_profile(entries, user_id=_USER)


def _name_row(value: str, *, origin: str = "user_hitl", trust: str = "verified") -> dict[str, object]:
    return {"value": value, PROFILE_SLOT_KEY: "user.preferred_name", "origin": origin, "trust": trust}


def _slot_row(slot: str, value: str, *, trust: str = "verified") -> dict[str, object]:
    return {"value": value, PROFILE_SLOT_KEY: slot, "origin": "sed_me", "trust": trust}


def _sed_name_parts() -> tuple[dict[str, object], ...]:
    return (
        _name_row("Дарья"),
        _slot_row("user.first_name", "Дарья"),
        _slot_row("user.middle_name", "Олеговна"),
        _slot_row("user.last_name", "Кузнецова"),
    )


def test_a_full_name_ask_states_the_verified_name_parts() -> None:
    """H15: «как меня зовут полностью» must not stop at the addressing form."""
    reply = render_identity_reply(
        _projection(*_sed_name_parts()),
        locale="ru-RU",
        user_text="как меня зовут полностью",
    )

    assert "Кузнецова" in reply
    assert "Дарья" in reply
    assert "Олеговна" in reply


def test_a_plain_name_ask_keeps_the_addressing_form() -> None:
    reply = render_identity_reply(
        _projection(*_sed_name_parts()),
        locale="ru-RU",
        user_text="как меня зовут?",
    )

    assert reply == "Вас зовут Дарья."
    assert "Кузнецова" not in reply


def test_a_full_name_ask_without_verified_parts_falls_back_to_the_known_name() -> None:
    """No surname/given-name facts → the composed form would be a guess (I8)."""
    reply = render_identity_reply(
        _projection(_name_row("Дарья")),
        locale="ru-RU",
        user_text="как меня зовут полностью",
    )

    assert reply == "Вас зовут Дарья."


def test_an_unverified_name_part_is_not_composed_into_a_full_name() -> None:
    rows = (
        _name_row("Дарья"),
        _slot_row("user.first_name", "Дарья"),
        _slot_row("user.middle_name", "Олеговна", trust="inferred"),
        _slot_row("user.last_name", "Кузнецова"),
    )

    reply = render_identity_reply(
        _projection(*rows),
        locale="ru-RU",
        user_text="как меня зовут полностью",
    )

    assert "Кузнецова Дарья" in reply
    assert "Олеговна" not in reply


def test_a_verified_name_is_stated_without_persona() -> None:
    reply = render_identity_reply(_projection(_name_row("Геннадий")), locale="ru-RU")

    assert "Геннадий" in reply
    assert _PERSONA not in reply
    assert "?" not in reply, "a known name is a statement, not a question"


def test_the_name_is_not_transliterated() -> None:
    reply = render_identity_reply(_projection(_name_row("Геннадий")), locale="ru-RU")

    assert _TRANSLITERATION not in reply
    assert "Геннадий" in reply


def test_an_empty_profile_asks_exactly_one_question() -> None:
    reply = render_identity_reply(_projection(), locale="ru-RU")

    assert reply.count("?") == 1
    assert "обращаться" in reply
    assert _PERSONA not in reply


def test_an_inferred_name_is_never_asserted() -> None:
    reply = render_identity_reply(
        _projection(_name_row("Иванов И.И.", origin="extract", trust="inferred")),
        locale="ru-RU",
    )

    assert "?" in reply, "an unverified name is a confirmation request"
    assert reply.endswith("?"), "hypothesis is a question, not «Вас зовут X.»"
    assert not reply.rstrip().endswith("."), "an inferred value must not become a claim about the user"
    assert "Иванов И.И." in reply, "the user can still recognise and confirm it"
    assert "Вас зовут" in reply


def test_the_locale_chooses_the_language_not_the_fact() -> None:
    projection = _projection(_name_row("Геннадий"))

    assert render_identity_reply(projection, locale="en-US").startswith("Your name is")
    # SED default register is «вы» (P3b): unset → formal FTL variant.
    assert render_identity_reply(projection, locale="ru-RU").startswith("Вас зовут")


def test_an_unknown_locale_falls_back_by_script() -> None:
    """ADR 0020: `und` is resolved by the prose's script, never assumed to be Russian.

    A Cyrillic turn with an unresolved tag still reads in Russian (the script's shipped
    language). With no prose there is no script to read: the line is dropped and counted
    as ``unresolved`` instead of silently claiming «Тебя зовут» for a language the user
    never used.
    """
    projection = _projection(_name_row("Геннадий"))

    assert resolve_language("und", "Привет, как меня зовут?") == "ru"
    assert render_identity_reply(projection, locale="und") == ""


def test_repair_acknowledges_and_restates_the_name() -> None:
    signal = CorrectionSignal(retracted="меня зовут геннадий", corrected="меня зовут геннадий петров")
    reply = repair_after_correction(signal, _projection(_name_row("Геннадий")), locale="ru-RU")

    assert reply.startswith("Извини"), "the correction opens with an acknowledgement"
    assert "Геннадий" in reply
    assert _PERSONA not in reply
    assert "Привет" not in reply, "no greeting: the user did not greet, they corrected"


def test_repair_never_wraps_a_question_in_an_apology() -> None:
    """C5: «Извини, я ошибся — как к тебе обращаться?» re-asks what was just answered.

    The empty profile has no corrected fact to restate, so the renderer refuses: the
    caller falls back to the plain question (``render_identity_answer``), and the
    apology+question pair cannot be produced by our own code.
    """
    signal = CorrectionSignal(retracted="меня зовут геннадий", corrected="меня зовут геннадий петров")

    assert repair_after_correction(signal, _projection(), locale="ru-RU") == ""
    assert repair_after_correction(signal, None, locale="ru-RU") == ""


def test_a_correction_with_a_fact_is_acknowledged_without_a_question() -> None:
    signal = CorrectionSignal(retracted="меня зовут геннадий", corrected="меня зовут геннадий петров")
    reply = render_identity_answer(_projection(_name_row("Геннадий")), locale="ru-RU", correction=signal)

    assert reply.startswith("Извини")
    assert "Геннадий" in reply
    assert "?" not in reply


def test_a_correction_without_a_fact_falls_back_to_one_plain_question() -> None:
    signal = CorrectionSignal(retracted="меня зовут геннадий", corrected="меня зовут геннадий петров")
    reply = render_identity_answer(_projection(), locale="ru-RU", correction=signal)

    assert "Извини" not in reply, "no apology without a corrected fact"
    assert reply.count("?") == 1


@pytest.mark.parametrize("locale", ("ru-RU", "en-US"))
def test_no_reply_ever_repeats_the_assistant_name_as_the_users(locale: str) -> None:
    reply = render_identity_reply(_projection(_name_row("Геннадий")), locale=locale)

    assert _PERSONA not in reply
    assert "Меня зовут" not in reply


def test_a_why_about_addressing_is_not_rendered_from_the_fact() -> None:
    """ADR 0020: the behaviour ask is language, not a fact read.

    «Почему ты не обращаешься ко мне по имени?» is no longer answered by a deterministic
    renderer here: it goes through normal generation with `KNOWN FACTS` and `ADDRESS
    FORMALITY` in context. The identity module must not grow a third sentence shape — the
    predicate that produced it is deleted, and its behaviour is covered by the golden cases
    in ``tests/golden/test_addressing_behaviour.py``.
    """
    import palatium_ai.application.services.identity_reply as identity_reply

    assert not hasattr(identity_reply, "render_addressing_answer")
