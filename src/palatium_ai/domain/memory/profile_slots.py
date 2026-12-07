# src/palatium_ai/domain/memory/profile_slots.py

"""Shipped copy for the profile slot questions — the single owner (SPEC-005 §7).

The question «Как к вам обращаться?» used to live next to the answer it belongs to
(``application/services/identity_reply.py``). It now lives beside the slot it asks about,
because two components need it:

* the renderer, which asks it when the profile is empty;
* the resolver, which must recognise the *same* wording in the previous assistant answer to
  understand that a short reply is the slot value, not a new intent (owner hypothesis,
  2026-11-21).

Keeping two copies of the sentence would let the resolver stop recognising the question the
moment someone edits the wording — a silent return of the name-ask loop.

P3b: SED default register is «вы». Informal («тебе»/«ты») is not shipped as the ask form.
Legacy «Как к тебе…» remains in recognition via ``name_question_templates`` extras if needed.
"""

from __future__ import annotations

from palatium_ai.domain.memory.profile_facts import ProfileSlot

#: The slot each shipped question asks for. A new asking slot adds a row here, not a branch
#: at the call site (the renderer and the resolver read the same table).
SLOT_QUESTION: dict[ProfileSlot, dict[str, str]] = {
    "user.preferred_name": {
        "ru": "Как к вам обращаться?",
        "en": "What should I call you?",
    },
    "user.location": {
        "ru": "Где вы живёте?",
        "en": "Where do you live?",
    },
    "user.locale": {
        "ru": "На каком языке вам удобнее отвечать?",
        "en": "Which language should I use with you?",
    },
    "user.org": {
        "ru": "В какой организации вы работаете?",
        "en": "Which organisation do you work at?",
    },
}

#: Confirmation form, used when the profile holds an *inferred* value (ADR 0008: it may be
#: asked about, never asserted). The placeholder is the stored value.
SLOT_QUESTION_UNCONFIRMED: dict[ProfileSlot, dict[str, str]] = {
    # Bare-name / inferred: question form only — never «Вас зовут X.» (assertion).
    "user.preferred_name": {
        "ru": "Вас зовут {name}?",
        "en": "Is your name {name}?",
    },
    "user.location": {
        "ru": "Где вы живёте? У меня есть запись «{name}» — подтвердите, если это так.",
        "en": 'Where do you live? I have a note "{name}" — confirm if that is right.',
    },
}

#: Honest missing copy when the ask targets a slot that is empty (never fall back to
#: another slot's question — that produced the «где я живу?» → name re-ask loop).
SLOT_MISSING: dict[ProfileSlot, dict[str, str]] = {
    "user.preferred_name": {
        "ru": "Я пока не знаю, как к вам обращаться. Напишите имя — запомню.",
        "en": "I do not have a stored name for you yet. Tell me what to call you and I will remember.",
    },
    "user.location": {
        "ru": "Я пока не знаю, где вы живёте. Напишите город — запомню.",
        "en": "I do not have a stored location for you yet. Tell me the city and I will remember.",
    },
}

#: Legacy informal name asks still recognised by the short-answer resolver (C4: user may
#: have answered an older «тебе» card). Not used as the shipped ask form.
_LEGACY_NAME_ASK_RU: tuple[str, ...] = (
    "Как к тебе обращаться?",
    "Тебя зовут {name}?",
)

#: Same for the location slot: the «ты» form shipped before the tone moved to «вы», so a
#: thread opened yesterday still holds it. Recognising it keeps a literal answer
#: («Минск») from being re-read as a fresh intent — the ask loop the resolver exists for.
_LEGACY_LOCATION_ASK_RU: tuple[str, ...] = ("Где ты живёшь?",)


def slot_question_templates(slot: ProfileSlot) -> tuple[str, ...]:
    """Every shipped wording that asks for one slot, in every shipped locale."""
    return (
        *SLOT_QUESTION.get(slot, {}).values(),
        *SLOT_QUESTION_UNCONFIRMED.get(slot, {}).values(),
    )


def name_question_templates() -> tuple[str, ...]:
    """Wording of the name question, all locales — what the resolver must recognise."""
    return (*slot_question_templates("user.preferred_name"), *_LEGACY_NAME_ASK_RU)


def location_question_templates() -> tuple[str, ...]:
    """Wording of the location question, all locales — resolver recognition set."""
    return (*slot_question_templates("user.location"), *_LEGACY_LOCATION_ASK_RU)


def slot_missing_templates(slot: ProfileSlot) -> tuple[str, ...]:
    """Honest-missing copy for one slot (every shipped locale)."""
    return tuple(SLOT_MISSING.get(slot, {}).values())


__all__ = [
    "SLOT_MISSING",
    "SLOT_QUESTION",
    "SLOT_QUESTION_UNCONFIRMED",
    "location_question_templates",
    "name_question_templates",
    "slot_missing_templates",
    "slot_question_templates",
]
