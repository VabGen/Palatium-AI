# src/palatium_ai/domain/memory/addressing_profile.py

"""Map an addressing preference extract onto the canonical name profile slot (D4).

Sleep-time MemoryKeeper may emit ``key_hint=addressing`` under ``add-*``. The
identity path only reads ``profile:user.preferred_name``. Without a bridge, the
assistant can *use* the name from preference hints while ``load_profile`` stays
empty and re-asks «Как к тебе обращаться?».

This module is pure: it decides whether a candidate carries a nominal name and
what value to store. Trust stays ``inferred`` (ADR 0008: extract cannot be
verified); the user confirms via the unconfirmed-name question.
"""

from __future__ import annotations

from palatium_ai.domain.agents.memory_keeper import MemoryFactCandidate
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy

#: key_hint values that mean "how to address the user", not a UI theme preference.
_ADDRESSING_HINTS: frozenset[str] = frozenset(
    {
        "addressing",
        "preferred-name",
        "preferred_name",
        "preferredname",
        "name",
        "call-me",
        "call_me",
    },
)


def addressing_key_hint(key_hint: str | None) -> bool:
    """True when the extractor labelled this fact as addressing/name."""
    if not key_hint:
        return False
    slug = key_hint.strip().lower().replace(" ", "-")
    return slug in _ADDRESSING_HINTS or slug.startswith("addressing")


def preferred_name_from_addressing_fact(fact: MemoryFactCandidate) -> str | None:
    """Nominal preferred name carried by an addressing preference, or ``None``.

    Prefer the evidence quote (user's own words), then the fact text. Only a
    stated-profile pattern or a short nominal token is accepted — never a free
    paraphrase of the keeper prose.
    """
    if not addressing_key_hint(fact.key_hint):
        return None
    for source in (fact.evidence_quote, fact.text):
        if not source or not str(source).strip():
            continue
        stated = ExtractAdmissionPolicy.stated_profile_fact(str(source))
        if stated is not None and stated.slot == "user.preferred_name":
            return stated.value
        # Bare evidence «Alex» after key_hint=addressing is the value itself.
        nominal = SlotAnswerPolicy.nominal_value(str(source))
        if nominal is not None:
            return nominal
    return None


__all__ = [
    "addressing_key_hint",
    "preferred_name_from_addressing_fact",
]
