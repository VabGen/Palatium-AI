# src/palatium_ai/domain/policies/extract_admission.py

"""Admission for the implicit per-turn memory **extract** (060, 080, D3).

Every finished turn used to enqueue a sleep-time extract job, and each job is one
MemoryKeeper LLM call over the last dialog window (~12k chars + up to 20 known
facts). Firing it on "спасибо" prices a frontier-tier call for a turn that carries
nothing a later turn could recall.

Admission used to be decided by the turn's axes — ``task_kind`` and the selected
strategy: ``social_conversation`` / ``identity_question`` / ``clarification_needed``
and ``ack_only`` / ``format_only`` / ``clarify`` / ``memory_lookup`` denied the job.
That axis test is *not* evidence that the user stated nothing: the four captures from
18.11 to 21.11 skip ``reason=task_kind:social_conversation`` on the very turn the user
gave their name, and the next turn asks for it again. The axes describe the shape of the
**answer**; a fact arrives on any shape of turn, and only the extractor can tell which
sentence is durable.

So admission is inverted (D3): **write is allowed by default**, and a denial must name a
structural fact about the turn — never its topic, length or phrasing (055):

======================================  ==============================================
``use_memory_disabled``                 isolation switch (W11): hide the durable write
``no_user_text``                        no user-authored words — no fact could be stated
``choice_payload``                      machine envelope of a card click, not a statement
``phatic_without_content``              every word is greeting/thanks/politeness
======================================  ==============================================

Everything else is admitted. ``profile_capture`` is no longer an exception to a denial:
it only *annotates* an already-admitted turn with the slot the user stated explicitly
(«меня зовут Геннадий», «пиши по-русски», «я работаю в …», SPEC-005 §11 п.1). The
predicate reads ``user_text`` only, never attachment content (ADR-0008); an annotation
changes the log line, not the decision.

Pure policy: no I/O, no config reads, deterministic.
"""

from __future__ import annotations

import re

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel, Field

from palatium_ai.core.prompting.fences import contains_envelope_marker
from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy
from palatium_ai.domain.memory.profile_facts import ProfileSlot
from palatium_ai.domain.policies.slot_answer import SlotAnswer, SlotAnswerPolicy
from palatium_ai.domain.policies.types import TaskKind

#: Tokens that carry no fact on their own: greetings, thanks, acknowledgements and the
#: politeness that frames small talk. A *closed grammatical class*, like the pronouns in
#: ``AddressFormalityPolicy`` — not topic vocabulary. A turn whose every token is here
#: states nothing a later turn could recall, which is the structural fact D3 requires a
#: denial to name. One content word («привет, я работаю в Стройинвест») leaves the class
#: and the turn is admitted as before.
_PHATIC_TOKENS: frozenset[str] = frozenset(
    {
        "привет",
        "приветик",
        "здравствуй",
        "здравствуйте",
        "доброе",
        "добрый",
        "доброй",
        "день",
        "утро",
        "вечер",
        "хай",
        "салют",
        "спасибо",
        "спс",
        "благодарю",
        "пока",
        "прощай",
        "бывай",
        "свидания",
        "увидимся",
        "как",
        "дела",
        "делишки",
        "ты",
        "вы",
        "у",
        "тебя",
        "вас",
        "что",
        "нового",
        "слышно",
        "сам",
        "сама",
        "хорошо",
        "отлично",
        "супер",
        "класс",
        "ок",
        "окей",
        "ага",
        "угу",
        "да",
        "нет",
        "понял",
        "поняла",
        "понятно",
        "ясно",
        "пожалуйста",
        "извини",
        "извините",
        "прости",
        "простите",
        "рад",
        "рада",
        # Affirmation shells around thanks («да то что надо спасибо», «я норм»).
        "я",
        "то",
        "надо",
        "это",
        "вот",
        "именно",
        "норм",
        "нормально",
        "hi",
        "hello",
        "hey",
        "thanks",
        "thank",
        "you",
        "thx",
        "bye",
        "goodbye",
        "good",
        "morning",
        "evening",
        "day",
        "how",
        "are",
        "is",
        "it",
        "going",
        "whats",
        "up",
        "there",
        "ok",
        "okay",
        "yeah",
        "yes",
        "no",
        "please",
        "sorry",
    },
)

#: A phatic line is a line. Beyond this many words the user has said something with
#: content (a directive, a correction, a fact without a profile slot) → admit.
_MAX_PHATIC_TOKENS: Final = 6

#: Explicit deny list (D3): reason → why this turn cannot carry a new fact.
#:
#: The table *is* the contract. A reason that is not here cannot deny a turn, so the
#: admission of a fact-carrying turn cannot regress into an unstated axis rule again.
_DENY_REASONS: Mapping[str, str] = MappingProxyType(
    {
        "use_memory_disabled": "isolation switch (W11): the user asked not to keep memory",
        "no_user_text": "the turn has no user-authored words, so no fact could be stated",
        "choice_payload": "user text is the machine envelope of a card click, not a statement",
        "phatic_without_content": ("every word is a greeting, thanks or politeness: the turn states nothing recallable"),
    },
)

#: Admission reason shape for the profile annotation. Exported so the log line that reports
#: a profile capture parses the same string the policy produced (one format, not two).
PROFILE_CAPTURE_REASON_PREFIX = "profile_capture:"

#: Admission reason for a slot the resolver understood from the assistant's own question
#: («Как к тебе обращаться?» → «гена»). Separate prefix because no phrase was matched: the
#: value came from the exchange, and the log must be able to tell the two apart.
PROFILE_SLOT_REASON_PREFIX = "profile_slot:"

#: Self-identification, stated locale, organisation and location — profile slots
#: (SPEC-005). Each pattern is an explicit *act of saying*, never an inference:
#: «я работаю в X» / «я живу в X» are statements; «файл из X» is not.
#:
#: Third element says whether the pattern carries the value in group 1. Only an act that
#: puts a value directly after the phrase does: «меня зовут Геннадий» / «я живу в Минске»
#: name the value, while «обращайся ко мне по имени» only says the name matters — there
#: is nothing on the page to store, and inventing it would be a guess (D4).
_PROFILE_SIGNAL_PATTERNS: tuple[tuple[ProfileSlot, re.Pattern[str], bool], ...] = (
    (
        # «меня зовут Геннадий» is a statement; «как меня зовут?» is a question and must not
        # be annotated — hence the required value token after the phrase.
        "user.preferred_name",
        re.compile(
            r"\b(?:меня зовут|зови(?:те)? меня)\s+([^\s!?.,;:]+)",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        # «обращайся ко мне по имени» — the slot, not a value. Kept as its own row so the
        # annotation still fires on the turn while no value is invented.
        "user.preferred_name",
        re.compile(r"\bобраща(?:йся|йтесь) ко мне\b", re.IGNORECASE),
        False,
    ),
    (
        "user.preferred_name",
        re.compile(
            r"\b(?:my name is|call me)\s+(?!(?:back|later|tomorrow|tonight|when|if)\b)([^\s!?.,;:]+)",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        # «я живу в Минске» / «живу в городе X» — location statement (not org «мы из»).
        "user.location",
        re.compile(
            r"\b(?:я\s+)?живу\s+(?:в|во)\s+(?:городе\s+|г\.?\s*)?"
            r"([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.location",
        re.compile(
            r"\bя\s+из\s+(?:города\s+|г\.?\s*)?"
            r"([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.location",
        re.compile(
            r"\b(?:i\s+live\s+in|i'?m\s+from|i\s+am\s+from)\s+"
            r"([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        # Closed language token → locale code in ``stated_profile_fact`` (not free text).
        "user.locale",
        re.compile(
            r"\b(?:пиши|отвечай|говори|общайся)\b[^.!?\n]{0,32}"
            r"\b(по-русски|по-английски|по-белорусски|на русском|на английском|на белорусском)\b",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.locale",
        re.compile(
            r"\b(?:reply|answer|write|speak|talk)\b[^.!?\n]{0,32}"
            r"\bin (russian|english|belarusian)\b",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.org",
        re.compile(
            r"\b(?:я работаю в|работаю в)\s+([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.org",
        re.compile(
            r"\b(?:наша (?:организация|компания)|мы из)\s+[—\-]?\s*"
            r"([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
    (
        "user.org",
        re.compile(
            r"\b(?:i work (?:at|for)|our (?:company|organization|organisation))\s+"
            r"([^\s!?.,;:]+(?:\s+[^\s!?.,;:]+){0,2})",
            re.IGNORECASE,
        ),
        True,
    ),
)

#: Closed map from a stated language token to a BCP-47 locale (D4 — no free inference).
_LOCALE_TOKEN_TO_CODE: dict[str, str] = {
    "по-русски": "ru-RU",
    "на русском": "ru-RU",
    "russian": "ru-RU",
    "по-английски": "en-US",
    "на английском": "en-US",
    "english": "en-US",
    "по-белорусски": "be-BY",
    "на белорусском": "be-BY",
    "belarusian": "be-BY",
}

#: Words that can follow a stating phrase without being a value: a closed grammatical class
#: (prepositions, temporals, politeness), not topic vocabulary. «зови меня когда будет
#: время» must not store «когда» as a name — a wrong profile fact is worse than a missed one.
_NON_VALUE_FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "когда",
        "если",
        "потом",
        "позже",
        "завтра",
        "сегодня",
        "сейчас",
        "всегда",
        "по",
        "на",
        "в",
        "во",
        "с",
        "со",
        "про",
        "для",
        "у",
        "к",
        "ко",
        "из",
        "от",
        "о",
        "об",
        "не",
        "же",
        "ли",
        "when",
        "if",
        "back",
        "later",
        "tomorrow",
        "tonight",
        "after",
        "before",
        "please",
    },
)

#: Clause delimiters that may precede an act of stating. «Привет! Меня зовут Геннадий» is a
#: statement; «как меня зовут, напомни» is a question with the same words, and the phrase
#: there is preceded by an interrogative — structural position, not a phrase list.
_CLAUSE_DELIMITERS: frozenset[str] = frozenset(".,;:!?—-\"'«»()[]\n\r\t")


def _starts_clause(text: str, start: int) -> bool:
    """True when ``start`` opens a clause (string boundary or after a delimiter)."""
    index = start - 1
    while index >= 0 and text[index].isspace():
        index -= 1
    return index < 0 or text[index] in _CLAUSE_DELIMITERS


class ExtractAdmissionDecision(BaseModel):
    """Outcome of ``ExtractAdmissionPolicy`` for one finished turn."""

    model_config = {"frozen": True}

    admit: bool
    reason: str = Field(min_length=1, max_length=64)


class ExtractAdmissionPolicy:
    """Pure domain policy: does this turn belong in medium-term memory?"""

    #: The deny table, exposed so callers/tests can read the contract instead of guessing it.
    DENY_REASONS: Final[Mapping[str, str]] = _DENY_REASONS

    @staticmethod
    def is_phatic_only(user_text: str) -> bool:
        """True when the turn is small talk: every word is greeting/thanks/politeness.

        Evidence, in the order it is read:

        * the words are the user's own — an envelope or a fence is not a sentence;
        * no digits: «42» alone may be a fact the extractor can use, and a number cannot be
          ruled out by a vocabulary of greetings;
        * every token belongs to the closed phatic class above, and there are at most
          ``_MAX_PHATIC_TOKENS`` of them. One content word leaves the class.

        A turn with no words at all («🙂», «!!!») is phatic: there is no proposition, so
        nothing to extract. Punctuation never carries a fact.
        """
        from palatium_ai.domain.policies.locale import ReplyLocalePolicy

        prose = ReplyLocalePolicy.strip_non_prose(user_text)
        if contains_envelope_marker(prose) or any(char.isdigit() for char in prose):
            return False
        tokens = re.findall(r"[a-zа-яё]+", prose.casefold())
        if len(tokens) > _MAX_PHATIC_TOKENS:
            return False
        return all(token in _PHATIC_TOKENS for token in tokens)

    @classmethod
    def profile_capture_signal(cls, user_text: str) -> ProfileSlot | None:
        """Profile slot the user explicitly stated in this turn, or ``None`` (SPEC-005 §11 п.1).

        Reads the user's own words only. Attachment content never reaches this predicate, so a
        name inside a contract cannot become a profile fact through admission (ADR-0008).
        """
        text = user_text.strip()
        if not text:
            return None
        for slot, pattern, _ in _PROFILE_SIGNAL_PATTERNS:
            if pattern.search(text):
                return slot
        return None

    @classmethod
    def stated_profile_fact(cls, user_text: str) -> SlotAnswer | None:
        """Slot **and** literal value the user stated in this turn, or ``None`` (D4).

        The write side of the same predicate ``profile_capture_signal`` uses: one pattern
        table, two views. The caller stores the value under ``profile:<slot>`` — the one key
        the profile read asks for — so the next turn finds it without a model and without
        depending on how many newer memories accumulated.

        Four structural conditions, no topic lists:

        * the phrase must open a clause — «как меня зовут, напомни» has the same words as
          «меня зовут Геннадий» and must not write «напомни» as a name;
        * the pattern must actually carry a value («обращайся ко мне по имени» does not);
        * the value must be nominal by ``SlotAnswerPolicy.nominal_value`` — the same rule the
          slot-answer path uses, so «да»/«потом»/a whole sentence never becomes a name;
        * the token must not be a function word («зови меня когда будет время» → «когда»).

        Untrusted fences are not the user's own sentence: a pasted contract containing
        «меня зовут Иванов И.И.» must not become the profile (ADR-0008).
        """
        text = user_text.strip()
        if not text or contains_envelope_marker(text):
            return None
        for slot, pattern, captures_value in _PROFILE_SIGNAL_PATTERNS:
            if not captures_value:
                continue
            for match in pattern.finditer(text):
                if not _starts_clause(text, match.start()):
                    continue
                raw = match.group(1)
                if slot == "user.locale":
                    mapped = _LOCALE_TOKEN_TO_CODE.get(raw.casefold())
                    if mapped is None:
                        continue
                    return SlotAnswer(slot=slot, value=mapped, reason="stated_profile_fact")
                value = SlotAnswerPolicy.nominal_value(raw)
                if value is None or value.casefold() in _NON_VALUE_FUNCTION_WORDS:
                    continue
                return SlotAnswer(slot=slot, value=value, reason="stated_profile_fact")
        return None

    @classmethod
    def decide(
        cls,
        *,
        task_kind: TaskKind | str | None,
        strategy: str | None,
        use_memory: bool = True,
        user_text: str | None = None,
        slot_answer: ProfileSlot | None = None,
    ) -> ExtractAdmissionDecision:
        """Admit by default; deny only what the deny table names (D3, 060).

        ``task_kind`` and ``strategy`` are accepted (callers already have them, the log needs
        them) but cannot deny: the axes describe the answer's shape, not whether a fact was
        stated. ``user_text=None`` means "the caller did not provide the words" and admits
        (fail-open: an unclassified caller must not stop learning); ``user_text=""`` means
        "there were no words", which is the ``no_user_text`` denial.

        ``use_memory=False`` denies first, so a stated name never writes through the
        isolation switch. ``slot_answer`` — the value the resolver understood from the
        assistant's own slot question — admits and annotates even when the turn's words are
        just the bare value («гена»).
        """
        if not use_memory:
            return ExtractAdmissionDecision(admit=False, reason="use_memory_disabled")
        if slot_answer is not None:
            return ExtractAdmissionDecision(admit=True, reason=f"{PROFILE_SLOT_REASON_PREFIX}{slot_answer}")
        if user_text is None:
            return ExtractAdmissionDecision(admit=True, reason="admitted")
        text = user_text.strip()
        if not text:
            return ExtractAdmissionDecision(admit=False, reason="no_user_text")
        if ChoiceResumePolicy.try_parse_graph_user_text(text) is not None:
            return ExtractAdmissionDecision(admit=False, reason="choice_payload")
        slot = cls.profile_capture_signal(text)
        if slot is not None:
            return ExtractAdmissionDecision(admit=True, reason=f"{PROFILE_CAPTURE_REASON_PREFIX}{slot}")
        # A stated slot is checked first (it may be phrased entirely in phatic words:
        # «зови меня гена»), so a fact never loses to the small-talk deny.
        if cls.is_phatic_only(text):
            return ExtractAdmissionDecision(admit=False, reason="phatic_without_content")
        return ExtractAdmissionDecision(admit=True, reason="admitted")


__all__ = [
    "PROFILE_CAPTURE_REASON_PREFIX",
    "PROFILE_SLOT_REASON_PREFIX",
    "ExtractAdmissionDecision",
    "ExtractAdmissionPolicy",
]
