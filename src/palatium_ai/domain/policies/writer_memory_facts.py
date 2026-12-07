# src/palatium_ai/domain/policies/writer_memory_facts.py

"""Verified, relevant, safe facts for the living writer (I8).

The writer may only see what the current user confirmed. Inferred guesses,
``contains_pii`` rows, and system-stamped locale/org are never offered as
«facts about you». Selection is structural (trust/origin/slot/token overlap) —
no phrase lists over user NL (055).
"""

from __future__ import annotations

from collections.abc import Sequence

from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileSlot
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

#: Locale/org set by the platform (Accept-Language, tenancy) are not user-stated facts.
_SYSTEM_ONLY_SLOTS: frozenset[ProfileSlot] = frozenset({"user.locale", "user.org"})

#: Hard cap on facts injected into one writer turn (budget, not a product knob).
DEFAULT_WRITER_FACT_LIMIT = 4

_EMPTY_OVERVIEW: dict[str, str] = {
    "ru": "Пока ничего о тебе не знаю. Расскажи — запомню с твоего подтверждения.",
    "en": "I do not know anything about you yet. Tell me and I will remember after you confirm.",
}


class WriterMemoryFactsPolicy:
    """Pure selection of writer-safe profile facts."""

    @classmethod
    def is_writer_safe(cls, fact: ProfileFact) -> bool:
        """Verified, non-PII, attributed to the user — not a system locale/org stamp."""
        _ = cls
        if fact.trust != "verified":
            return False
        if fact.contains_pii:
            return False
        if not (fact.text.strip() or fact.value.strip()):
            return False
        return not (fact.slot in _SYSTEM_ONLY_SLOTS and fact.origin == "system")

    @classmethod
    def select_for_writer(
        cls,
        facts: Sequence[ProfileFact],
        *,
        query: str,
        limit: int = DEFAULT_WRITER_FACT_LIMIT,
        user_id: str | None = None,
    ) -> tuple[ProfileFact, ...]:
        """Verified + relevant under ``limit``; inferred/PII/system stamps dropped."""
        owner = (user_id or "").strip()
        safe = [fact for fact in facts if cls.is_writer_safe(fact) and (not owner or fact.user_id == owner)]
        if not safe:
            return ()
        ranked = sorted(
            safe,
            key=lambda fact: (_relevance(fact, query), _recency(fact), fact.entry_key),
            reverse=True,
        )
        cap = max(1, min(int(limit), DEFAULT_WRITER_FACT_LIMIT))
        return tuple(ranked[:cap])

    @classmethod
    def honest_empty_overview(cls, *, locale: str) -> str:
        """Deterministic empty-memory overview — never invents a profile."""
        _ = cls
        lang = _language(locale)
        return _EMPTY_OVERVIEW.get(lang) or _EMPTY_OVERVIEW["ru"]


def _relevance(fact: ProfileFact, query: str) -> int:
    """Token overlap between the ask and fact text/value (structural, not a phrase list)."""
    ask_tokens = _tokens(query)
    if not ask_tokens:
        return 0
    hay = _tokens(f"{fact.text} {fact.value} {fact.slot or ''}")
    return len(ask_tokens & hay)


def _recency(fact: ProfileFact) -> float:
    if fact.valid_at is None:
        return 0.0
    return fact.valid_at.timestamp()


def _tokens(text: str) -> frozenset[str]:
    return frozenset(part for part in text.casefold().replace(".", " ").split() if part)


def _language(locale: str) -> str:
    normalized = ReplyLocalePolicy.normalize(locale) or ""
    lang = normalized.split("-", 1)[0]
    if lang in _EMPTY_OVERVIEW:
        return lang
    family = ReplyLocalePolicy.locale_script_family(normalized or "und")
    if family == "latin":
        return "en"
    return "ru"


__all__ = ["DEFAULT_WRITER_FACT_LIMIT", "WriterMemoryFactsPolicy"]
