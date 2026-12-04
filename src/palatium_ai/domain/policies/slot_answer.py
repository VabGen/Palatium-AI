# src/palatium_ai/domain/policies/slot_answer.py

"""Resolve a short reply to the assistant's own slot question into a profile slot value.

The observed loop: the assistant asks «Как к тебе обращаться?», the user answers «гена», and
the next turn asks the very same question again. The reply was read as a *new intent*, so
nothing was written to the slot the question was about, and the profile stayed empty.

A reply is a slot value when **both** halves of the exchange are recognised, never by looking
at the reply alone:

* the previous assistant answer contains a shipped question for that slot
  (``domain/memory/profile_slots.py`` — our own wording, not a phrase list over user text);
* the user text is short and nominal: no digits, no question mark, at most three words, not a
  known acknowledgement, and not a sentence (a verb phrase or an ask stays a new intent).

Interrogatives (ru/en/uk) and any text containing ``?`` are refused **before** the
acknowledgement list — «где» / «а где я живу» must never become preferred_name.

This is a pure decision: no I/O, no locale tables beyond the shipped ones, no guessing of a
value that is not literally on the page.
"""

from __future__ import annotations

import re

from dataclasses import dataclass

from palatium_ai.domain.memory.profile_facts import ProfileSlot
from palatium_ai.domain.memory.profile_slots import (
    location_question_templates,
    name_question_templates,
    slot_question_templates,
)
from palatium_ai.domain.policies.copy_template import contains_any_template

#: A name/location is a word (or two/three), not a sentence. Above this the turn carries an ask.
_MAX_SLOT_VALUE_WORDS = 3
#: Display values are short by construction (``ProfileProjection`` refuses >120 chars).
_MAX_SLOT_VALUE_CHARS = 40

#: Leading particles stripped before the interrogative check («а где…», «ну когда…»).
_LEADING_PARTICLES: frozenset[str] = frozenset(
    {
        "а",
        "ну",
        "и",
        "ну-ка",
        "and",
        "well",
        "so",
        "but",
        "але",
        "то",
        "та",
    }
)

#: Question words — primary reject for preferred_name / location values (ru / en / uk).
_INTERROGATIVES: frozenset[str] = frozenset(
    {
        # ru
        "где",
        "куда",
        "когда",
        "кто",
        "что",
        "как",
        "почему",
        "зачем",
        "откуда",
        "сколько",
        "чей",
        "чья",
        "чьё",
        "чье",
        "каких",
        "какой",
        "какая",
        "какое",
        "какие",
        # en
        "where",
        "when",
        "who",
        "what",
        "how",
        "why",
        "which",
        "whose",
        "whom",
        # uk
        "де",
        "коли",
        "хто",
        "що",
        "як",
        "чому",
        "навіщо",
        "звідки",
        "скільки",
        "чий",
        "чия",
        "чиє",
        "який",
        "яка",
        "яке",
        "які",
    }
)

#: Affirmative replies that confirm a pending «Тебя зовут X?» hypothesis (not a name value).
_NAME_CONFIRM_ACKS: frozenset[str] = frozenset(
    {
        "да",
        "ага",
        "угу",
        "верно",
        "точно",
        "так",
        "ок",
        "окей",
        "yes",
        "yep",
        "yeah",
        "correct",
        "right",
        "confirm",
        "confirmed",
        "добре",
        "гаразд",
    }
)

#: Words that are answers to *something*, but never a name/location. Secondary to
#: interrogatives: replying «да» to a name question must not store «да» as the user's name.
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
        "ні",
        "так",
        "добре",
        "гаразд",
    }
)

#: Short denials after the assistant asserted a name («Тебя зовут …» → «нет»).
_NAME_DENIALS: frozenset[str] = frozenset(
    {
        "нет",
        "неверно",
        "неправильно",
        "ошибся",
        "ошибка",
        "не то",
        "не так",
        "это не так",
        "не зовут",
        "no",
        "wrong",
        "incorrect",
        "not me",
        "that's wrong",
        "thats wrong",
        "ні",
        "це не так",
    }
)

#: Prior assistant wording that invites a name offer (living addressing / name ask).
_NAME_INVITE_MARKERS: tuple[str, ...] = (
    "обращать",
    "зовут",
    "call you",
    "your name",
    "what should i call",
    "как тебя",
    "как к тебе",
    "как к вам",
    "как вас",
)

#: Prior assistant text looks like a preferred-name assertion (not the open slot question).
_NAME_ASSERTION_MARKERS: tuple[str, ...] = (
    "тебя зовут",
    "вас зовут",
    "зовут",
    "your name is",
    "your name's",
    "i'll call you",
    "i will call you",
    "call you",
    "тебе звати",
    "вас звати",
    "зватиму",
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
        "живу",
        "live",
        "from",
        "мешкаю",
    }
)

#: One word: letters, with an inner hyphen/apostrophe (Анна-Мария, O'Brien). No digits.
_WORD = re.compile(r"^[^\W\d_]+(?:[-'\u2019][^\W\d_]+)*$", re.UNICODE)
_EDGE_PUNCTUATION = " \t\r\n«»\"'`„“”;:,."
_REJECT_CHARS = "!<>=/\\|@#$%^&*()[]{}~"

#: Slot recognition order: name first (historical default), then location/locale/org.
_SLOT_TEMPLATES: tuple[tuple[ProfileSlot, tuple[str, ...]], ...] = (
    ("user.preferred_name", name_question_templates()),
    ("user.location", location_question_templates()),
    ("user.locale", slot_question_templates("user.locale")),
    ("user.org", slot_question_templates("user.org")),
)


@dataclass(frozen=True, slots=True)
class SlotAnswer:
    """A reply understood as the value of the slot the assistant just asked about."""

    slot: ProfileSlot
    value: str
    reason: str


class SlotAnswerPolicy:
    """Pure policy: is this user turn the value of the previous slot question?"""

    @classmethod
    def is_interrogative_text(cls, user_text: str) -> bool:
        """True when the text is a question or opens with a question word (ru/en/uk).

        Primary reject for nominal values — checked before ``_NON_NAME_REPLIES``.
        """
        _ = cls
        raw = (user_text or "").strip()
        if not raw:
            return False
        if "?" in raw or "\uff1f" in raw:
            return True
        words = [part.casefold().strip(_EDGE_PUNCTUATION) for part in raw.split() if part.strip()]
        words = [w for w in words if w]
        while words and words[0] in _LEADING_PARTICLES:
            words = words[1:]
        if not words:
            return False
        # Multi-word asks that still lead with a particle-stripped interrogative elsewhere
        # («скажи где я живу» stays a sentence via clause starters / length; keep closed).
        return words[0] in _INTERROGATIVES

    @classmethod
    def denies_stated_name(
        cls,
        *,
        prior_assistant_text: str | None,
        user_text: str,
    ) -> bool:
        """User rejects a name the assistant just asserted, without offering a replacement.

        When the prior turn asserted «Тебя зовут …» and the user answers «нет» / «неверно»,
        the stored preferred_name must be erased — not left as a verified fact.
        """
        prior = (prior_assistant_text or "").strip().casefold()
        if not prior:
            return False
        if not any(marker in prior for marker in _NAME_ASSERTION_MARKERS):
            return False
        # Open «Как к тебе обращаться?» is capture, not denial. Hypothesis «Тебя зовут X?»
        # still accepts «нет» — that clears the inferred staging (bare-name confirm).
        from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION

        open_ask = (
            *SLOT_QUESTION.get("user.preferred_name", {}).values(),
            # Legacy informal ask still recognised so «нет» after it is capture, not erase.
            "Как к тебе обращаться?",
        )
        if contains_any_template(prior_assistant_text or "", open_ask):
            return False
        if cls.nominal_value(user_text) is not None:
            return False
        folded = " ".join((user_text or "").split()).casefold().strip(_EDGE_PUNCTUATION)
        if not folded:
            return False
        if folded in _NAME_DENIALS or folded in {"нет", "no", "ні"}:
            return True
        if folded.startswith(("не ", "not ")):
            return True
        return "не зовут" in folded or "not my name" in folded

    @classmethod
    def prior_invites_name(cls, prior_assistant_text: str | None) -> bool:
        """True when the prior answer was about the user's name / addressing."""
        _ = cls
        folded = " ".join((prior_assistant_text or "").split()).casefold()
        if not folded:
            return False
        return any(marker in folded for marker in _NAME_INVITE_MARKERS)

    @classmethod
    def bare_name_candidate(cls, user_text: str, *, prior_assistant_text: str | None = None) -> str | None:
        """A lone nominal token offered without «меня зовут» and without a prior slot ask.

        Only when the prior turn invited a name (addressing / name ask) — a cold «Минск»
        must not become preferred_name. Must not write verified: the runner stages
        ``inferred`` and asks «Тебя зовут X?».
        """
        if prior_assistant_text is not None and not cls.prior_invites_name(prior_assistant_text):
            return None
        value = cls.nominal_value(user_text)
        if value is None:
            return None
        # One token only — «Анна Мария» still goes through stated/slot paths.
        if len(value.split()) != 1:
            return None
        return value

    @classmethod
    def is_name_confirm_ack(cls, user_text: str) -> bool:
        """True when the user affirms a pending name hypothesis («да» / «yes»), not a name."""
        _ = cls
        folded = " ".join((user_text or "").split()).casefold().strip(_EDGE_PUNCTUATION)
        return bool(folded) and folded in _NAME_CONFIRM_ACKS

    @classmethod
    def prior_is_name_hypothesis(cls, prior_assistant_text: str | None) -> bool:
        """Prior turn asked the unconfirmed name question («Вас зовут X?» / legacy «Тебя…»)."""
        _ = cls
        from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION_UNCONFIRMED

        templates = (
            *SLOT_QUESTION_UNCONFIRMED.get("user.preferred_name", {}).values(),
            "Тебя зовут {name}?",  # legacy informal hypothesis (P3b still recognises)
        )
        return contains_any_template(prior_assistant_text or "", templates)

    @classmethod
    def resolve(
        cls,
        *,
        prior_assistant_text: str | None,
        user_text: str,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> SlotAnswer | None:
        """Return the slot value carried by ``user_text``, or ``None`` when it is a real ask.

        ``first_name`` / ``last_name`` are accepted for callers that already loaded the
        profile (P2a): possessive replies («мое») are **not** resolved here — they belong
        to ``AddressPreferencePolicy.resolve_slot_reply`` so an ambiguous «мое» can ask
        once with profile options instead of dying in ``_CLAUSE_STARTERS``.
        """
        _ = (first_name, last_name)
        if not (prior_assistant_text or "").strip():
            return None
        prior = prior_assistant_text or ""
        matched_slot: ProfileSlot | None = None
        for slot, templates in _SLOT_TEMPLATES:
            if contains_any_template(prior, templates):
                matched_slot = slot
                break
        if matched_slot is None:
            return None
        value = cls.nominal_value(user_text)
        if value is None:
            return None
        return SlotAnswer(slot=matched_slot, value=value, reason="slot_question_answer")

    @classmethod
    def nominal_value(cls, user_text: str) -> str | None:
        """The literal value, or ``None`` when the text is a sentence or an acknowledgement.

        Public because the fixed-phrase statement reader (``ExtractAdmissionPolicy``) must
        judge a captured token by the *same* rule — two nominal-value rules would let
        «меня зовут да» write a name that the slot-answer path refuses.
        """
        raw = (user_text or "").strip()
        if not raw or cls.is_interrogative_text(raw):
            # Interrogatives / «?» first — never a preferred name (alive «Тебя зовут Где»).
            return None
        if "\n" in raw or any(char in raw for char in _REJECT_CHARS):
            return None
        candidate = raw.strip(_EDGE_PUNCTUATION)
        words = candidate.split() if candidate else ()
        if (
            not candidate
            or len(candidate) > _MAX_SLOT_VALUE_CHARS
            or not words
            or len(words) > _MAX_SLOT_VALUE_WORDS
            or not all(_WORD.match(word) for word in words)
        ):
            return None
        folded_words = tuple(word.casefold() for word in words)
        if (
            candidate.casefold() in _NON_NAME_REPLIES
            or any(word in _CLAUSE_STARTERS for word in folded_words)
            or any(word in _INTERROGATIVES for word in folded_words)
        ):
            return None
        return candidate


__all__ = ["SlotAnswer", "SlotAnswerPolicy"]
