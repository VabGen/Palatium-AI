# src/palatium_ai/domain/policies/slot_answer.py

"""Resolve a short reply to the assistant's own slot question into a profile slot value.

The observed loop: the assistant asks «Как к тебе обращаться?», the user answers «гена», and
the next turn asks the very same question again. The reply was read as a *new intent*, so
nothing was written to the slot the question was about, and the profile stayed empty.

A reply is a slot value when **both** halves of the exchange are recognised, never by looking
at the reply alone:

* the previous assistant answer starts with a shipped question for that slot
  (``domain/memory/profile_slots.py`` — our own wording, not a phrase list over user text);
* the user text is short and nominal: no digits, no question mark, at most three words, not a
  known acknowledgement, and not a sentence (a verb phrase or an ask stays a new intent).

This is a pure decision: no I/O, no locale tables beyond the shipped ones, no guessing of a
value that is not literally on the page.
"""

from __future__ import annotations

import re

from dataclasses import dataclass

from palatium_ai.domain.memory.profile_facts import ProfileSlot
from palatium_ai.domain.memory.profile_slots import name_question_templates
from palatium_ai.domain.policies.copy_template import matches_any_template

#: A name is a word (or two), not a sentence. Above this the turn carries an ask of its own.
_MAX_SLOT_VALUE_WORDS = 3
#: Display values are short by construction (``ProfileProjection`` refuses >120 chars).
_MAX_SLOT_VALUE_CHARS = 40

#: Words that are answers to *something*, but never a name. Closed list: replying «да» to a
#: name question must not store «да» as the user's name.
_NON_NAME_REPLIES: frozenset[str] = frozenset(
    {
        "да",
        "нет",
        "ок",
        "окей",
        "ага",
        "угу",
        "не знаю",
        "не важно",
        "неважно",
        "потом",
        "позже",
        "не хочу",
        "yes",
        "no",
        "ok",
        "okay",
        "sure",
        "later",
        "dunno",
        "skip",
        "привет",
        "здравствуйте",
        "спасибо",
        "hi",
        "hello",
        "thanks",
        "thank you",
    },
)

#: A value that *talks about* the name is a sentence, not the name: «меня зовут гена» is
#: handled by the explicit-statement predicate (``ExtractAdmissionPolicy``), not here.
_CLAUSE_STARTERS: frozenset[str] = frozenset(
    {
        "я",
        "меня",
        "это",
        "зовут",
        "зови",
        "зовите",
        "обращайся",
        "обращайтесь",
        "моё",
        "мое",
        "i",
        "my",
        "me",
        "im",
        "call",
        "name",
        "its",
        "it's",
    },
)

#: One word: letters, with an inner hyphen/apostrophe (Анна-Мария, O'Brien). No digits.
_WORD = re.compile(r"^[^\W\d_]+(?:[-'\u2019][^\W\d_]+)*$", re.UNICODE)
_EDGE_PUNCTUATION = " \t\r\n«»\"'`„“”;:,."
_REJECT_CHARS = "?!<>=/\\|@#$%^&*()[]{}~"


@dataclass(frozen=True, slots=True)
class SlotAnswer:
    """A reply understood as the value of the slot the assistant just asked about."""

    slot: ProfileSlot
    value: str
    reason: str


class SlotAnswerPolicy:
    """Pure policy: is this user turn the value of the previous slot question?"""

    @classmethod
    def resolve(
        cls,
        *,
        prior_assistant_text: str | None,
        user_text: str,
    ) -> SlotAnswer | None:
        """Return the slot value carried by ``user_text``, or ``None`` when it is a real ask."""
        if not (prior_assistant_text or "").strip():
            return None
        if not matches_any_template(prior_assistant_text or "", name_question_templates()):
            return None
        value = cls.nominal_value(user_text)
        if value is None:
            return None
        return SlotAnswer(slot="user.preferred_name", value=value, reason="slot_question_answer")

    @classmethod
    def nominal_value(cls, user_text: str) -> str | None:
        """The literal value, or ``None`` when the text is a sentence or an acknowledgement.

        Public because the fixed-phrase statement reader (``ExtractAdmissionPolicy``) must
        judge a captured token by the *same* rule — two nominal-value rules would let
        «меня зовут да» write a name that the slot-answer path refuses.
        """
        raw = (user_text or "").strip()
        if not raw:
            return None
        if any(char in raw for char in _REJECT_CHARS):
            return None
        if "\n" in raw:
            return None
        candidate = raw.strip(_EDGE_PUNCTUATION)
        if not candidate or len(candidate) > _MAX_SLOT_VALUE_CHARS:
            return None
        words = candidate.split()
        if not words or len(words) > _MAX_SLOT_VALUE_WORDS:
            return None
        if not all(_WORD.match(word) for word in words):
            return None
        if candidate.casefold() in _NON_NAME_REPLIES:
            return None
        if any(word.casefold() in _CLAUSE_STARTERS for word in words):
            return None
        return candidate


__all__ = ["SlotAnswer", "SlotAnswerPolicy"]
