# src/palatium_ai/domain/memory/profile_slots.py

"""Shipped copy for the profile slot questions — the single owner (SPEC-005 §7).

The question «Как к тебе обращаться?» used to live next to the answer it belongs to
(``application/services/identity_reply.py``). It now lives beside the slot it asks about,
because two components need it:

* the renderer, which asks it when the profile is empty;
* the resolver, which must recognise the *same* wording in the previous assistant answer to
  understand that a short reply is the slot value, not a new intent (owner hypothesis,
  2026-11-21).

Keeping two copies of the sentence would let the resolver stop recognising the question the
moment someone edits the wording — a silent return of the «Как к тебе обращаться?» loop.
"""

from __future__ import annotations

from palatium_ai.domain.memory.profile_facts import ProfileSlot

#: The slot each shipped question asks for. A new asking slot adds a row here, not a branch
#: at the call site (the renderer and the resolver read the same table).
SLOT_QUESTION: dict[ProfileSlot, dict[str, str]] = {
    "user.preferred_name": {
        "ru": "Как к тебе обращаться?",
        "en": "What should I call you?",
    },
}

#: Confirmation form, used when the profile holds an *inferred* name (ADR 0008: it may be
#: asked about, never asserted). The placeholder is the stored value.
SLOT_QUESTION_UNCONFIRMED: dict[ProfileSlot, dict[str, str]] = {
    "user.preferred_name": {
        "ru": "Как к тебе обращаться? У меня есть запись «{name}» — подтверди, если это ты.",
        "en": 'What should I call you? I have a note "{name}" — confirm if that is you.',
    },
}


def slot_question_templates(slot: ProfileSlot) -> tuple[str, ...]:
    """Every shipped wording that asks for one slot, in every shipped locale."""
    return (
        *SLOT_QUESTION.get(slot, {}).values(),
        *SLOT_QUESTION_UNCONFIRMED.get(slot, {}).values(),
    )


def name_question_templates() -> tuple[str, ...]:
    """Wording of the name question, all locales — what the resolver must recognise."""
    return slot_question_templates("user.preferred_name")


__all__ = [
    "SLOT_QUESTION",
    "SLOT_QUESTION_UNCONFIRMED",
    "name_question_templates",
    "slot_question_templates",
]
