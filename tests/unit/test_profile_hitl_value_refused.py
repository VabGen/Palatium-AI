# tests/unit/test_profile_hitl_value_refused.py

"""V1 on the read side of memory: a stored fact may not print our protocol grammar.

The capture path already refuses such a value — ``SlotAnswerPolicy.nominal_value``
rejects ``<``, so «меня зовут <hitl-action …/>» never becomes a profile fact. But the
projection reads *rows*, not statements: a row written through memory HITL, or a row
from before that rule, can carry any string as ``user.preferred_name``. Measured before
the fix:

    project_profile([<row value='<hitl-action kind="confirm" label="x"/>'>]).usable_name
    → '<hitl-action kind="confirm" label="x"/>'
    render_identity_answer(...) → the tag, as the answer about the user

The client hides the tag on the markdown carrier (``sanitizeStreamMarkdown``) and paints
it on the typed one, so one stored value rendered two ways (050) — and the answer said
our grammar out loud (V1).

The rule chosen here is **refuse, not rewrite**: a profile value is stated as the user
gave it or not at all. Rewriting a person's own name to make it printable would misquote
them (I3/I11); printing it would show our notation as content. ``None`` is the honest
outcome — the identity answer then asks instead of asserting (I8 still holds: the answer
still comes from the facts store, which simply has nothing displayable).

The grammar is not restated here: ``domain.policies.hitl_markup`` owns it and
``formatter.icon_sanitizer`` re-exports the same objects, which the last test pins so a
second copy cannot appear (050 / C14).
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter import icon_sanitizer
from palatium_ai.application.services.identity_reply import render_identity_answer
from palatium_ai.domain.memory.profile_facts import ProfileSlot, project_profile
from palatium_ai.domain.policies import hitl_markup
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

_USER = "u-profile-hitl"
_TAG_ACTION = '<hitl-action kind="confirm" label="Отправить" risk="low" />'
_TAG_CHOICE = '<hitl-choice id="c1" options="да|нет"/>'
#: Values that are ordinary prose containing ``<`` — the guard must not eat a name.
_ORDINARY_VALUES = ("a < b", "сравнение a<b", "Иван", "<3", "5 > 3")

_SLOTS: tuple[ProfileSlot, ...] = (
    "user.preferred_name",
    "user.locale",
    "user.org",
    "user.location",
)


def _row(value: str, *, slot: ProfileSlot = "user.preferred_name") -> dict[str, object]:
    return {
        "entry_key": f"profile:{slot}",
        "key": f"profile:{slot}",
        "user_id": _USER,
        "text": value,
        "value": value,
        "slot": slot,
        "trust": "verified",
        "valid_at": "2026-11-20T10:00:00+00:00",
        "origin": "user_hitl",
        "contains_pii": False,
    }


def _project(value: str, *, slot: ProfileSlot = "user.preferred_name"):
    return project_profile([_row(value, slot=slot)], user_id=_USER)


def _displayed(projection, slot: ProfileSlot) -> str | None:
    if slot == "user.preferred_name":
        return projection.usable_name
    if slot == "user.locale":
        return projection.locale
    if slot == "user.location":
        return projection.usable_location
    return projection.org


# --- the read side ---------------------------------------------------------------


@pytest.mark.parametrize("slot", _SLOTS)
@pytest.mark.parametrize("value", (_TAG_ACTION, _TAG_CHOICE))
def test_a_stored_tag_is_never_stated_as_a_fact_about_the_user(slot: ProfileSlot, value: str) -> None:
    """A complete tag in a stored row has nothing displayable to say."""
    assert _displayed(_project(value, slot=slot), slot) is None


@pytest.mark.parametrize("value", ('<hitl-action kind="confirm"', "<hitl-", "<hitl"))
def test_a_truncated_tag_is_refused_too(value: str) -> None:
    """The stream can be cut anywhere; a stored half-tag is the same notation."""
    assert _project(value).usable_name is None


@pytest.mark.parametrize("value", _ORDINARY_VALUES)
def test_ordinary_prose_with_a_less_than_sign_still_shows(value: str) -> None:
    """The guard is ``<hitl-*``, not ``<``: a real name (or «a < b») is not notation."""
    assert _project(value).usable_name is not None


def test_the_identity_answer_asks_instead_of_printing_the_grammar() -> None:
    """The user reads a question, not ``<hitl-action …/>`` (V1 + I8: still from facts)."""
    projection = _project(_TAG_ACTION)

    answer = render_identity_answer(projection, locale="ru-RU")

    assert "<hitl" not in answer
    assert "hitl-" not in answer
    assert answer.strip()


def test_a_real_name_is_untouched_by_the_new_guard() -> None:
    """Positive control: the guard refuses notation, not names."""
    projection = _project("Иван")

    assert projection.usable_name == "Иван"
    assert "Иван" in render_identity_answer(projection, locale="ru-RU")


# --- the capture side (already correct; pinned so it cannot regress) --------------


@pytest.mark.parametrize(
    "statement",
    (
        f"Меня зовут {_TAG_ACTION}",
        f"Меня зовут {_TAG_CHOICE}",
        '<hitl-action kind="confirm"/> меня зовут Иван',
    ),
)
def test_the_statement_capture_still_refuses_a_tag_bearing_name(statement: str) -> None:
    assert ExtractAdmissionPolicy.stated_profile_fact(statement) is None


# --- one grammar, one owner ------------------------------------------------------


def test_the_formatter_and_the_profile_read_the_same_grammar() -> None:
    """``icon_sanitizer`` re-exports the domain objects — a second copy would fail here."""
    assert icon_sanitizer.strip_hitl_markup is hitl_markup.strip_hitl_markup
    assert icon_sanitizer.strip_hitl_markup_fields is hitl_markup.strip_hitl_markup_fields
    assert icon_sanitizer.strip_hitl_document_payload is hitl_markup.strip_hitl_document_payload
    assert icon_sanitizer.HITL_ACTION_TAG_RE is hitl_markup.HITL_ACTION_TAG_RE
    assert icon_sanitizer.HITL_CHOICE_TAG_RE is hitl_markup.HITL_CHOICE_TAG_RE


@pytest.mark.parametrize(
    "text, expected",
    (
        (_TAG_ACTION, True),
        (_TAG_CHOICE, True),
        ("<hitl-", True),
        ("Иван", False),
        ("a < b", False),
        ("", False),
    ),
)
def test_contains_hitl_markup_answers_the_refusal_question(text: str, expected: bool) -> None:
    assert hitl_markup.contains_hitl_markup(text) is expected
