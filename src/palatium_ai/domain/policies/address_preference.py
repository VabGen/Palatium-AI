# src/palatium_ai/domain/policies/address_preference.py

"""Address-by-firstName preference and possessive replies to a pending name ask (P2a).

Product norm (N1 / embedded assistant / identity paths): «по имени» means the given
``firstName``, not ``LastName F.M.`` and not a free-form clarify when firstName is known.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.memory.profile_slots import name_question_templates
from palatium_ai.domain.policies.copy_template import contains_any_template

AddressPreferenceKind = Literal["apply", "disambiguate"]

#: Explicit asks to use the given name (not the surname form).
_ADDRESS_BY_FIRST_NAME = re.compile(
    r"(?:"
    r"обраща(?:йся|йтесь)\s+(?:ко\s+мне\s+)?по\s+имени"
    r"|зови(?:те)?\s+(?:меня\s+)?по\s+имени"
    r"|по\s+имени(?:\s*,?\s*а\s+не\s+по\s+(?:фио|фамилии))?"
    r"|call\s+me\s+by\s+(?:my\s+)?first\s+name"
    r"|use\s+my\s+first\s+name"
    r")",
    re.IGNORECASE,
)

#: Possessive / deictic short replies that point at "my (real) name" after a slot ask.
_POSSESSIVE_REPLIES: frozenset[str] = frozenset(
    {
        "мое",
        "моё",
        "моя",
        "мой",
        "mine",
        "my",
        "me",
    }
)


@dataclass(frozen=True, slots=True)
class AddressPreferenceDecision:
    """Result of resolving an address preference or possessive slot reply."""

    kind: AddressPreferenceKind
    preferred_name: str | None = None
    ask_options: tuple[str, ...] | None = None
    reason: str = ""


class AddressPreferencePolicy:
    """Pure decisions: no I/O, no LLM."""

    @classmethod
    def resolve(
        cls,
        user_text: str,
        *,
        first_name: str | None,
        last_name: str | None = None,
    ) -> AddressPreferenceDecision | None:
        """Handle «обращайся по имени…» when firstName is already known from me/profile."""
        text = (user_text or "").strip()
        if not text or _ADDRESS_BY_FIRST_NAME.search(text) is None:
            return None
        first = (first_name or "").strip()
        if first:
            return AddressPreferenceDecision(
                kind="apply",
                preferred_name=first,
                reason="address_by_firstname",
            )
        last = (last_name or "").strip()
        if last:
            # No given name — cannot honour «по имени»; ask once with the surname only.
            return AddressPreferenceDecision(
                kind="disambiguate",
                ask_options=(last,),
                reason="address_by_firstname_missing_first",
            )
        return None

    @classmethod
    def resolve_slot_reply(
        cls,
        *,
        prior_assistant_text: str | None,
        user_text: str,
        first_name: str | None,
        last_name: str | None,
    ) -> AddressPreferenceDecision | None:
        """«мое» after our name ask → firstName, or one disambiguation with profile options."""
        if not contains_any_template(prior_assistant_text or "", name_question_templates()):
            return None
        folded = " ".join((user_text or "").casefold().split())
        if folded not in _POSSESSIVE_REPLIES:
            return None
        first = (first_name or "").strip()
        last = (last_name or "").strip()
        if first and last and first.casefold() != last.casefold():
            return AddressPreferenceDecision(
                kind="disambiguate",
                ask_options=(first, last),
                reason="possessive_ambiguous",
            )
        if first:
            return AddressPreferenceDecision(
                kind="apply",
                preferred_name=first,
                reason="possessive_firstname",
            )
        if last:
            return AddressPreferenceDecision(
                kind="apply",
                preferred_name=last,
                reason="possessive_lastname_only",
            )
        return None

    @classmethod
    def disambiguation_question(cls, options: tuple[str, ...], *, lang: str = "ru") -> str:
        """One closed question listing profile options — never an open «как тебя зовут?»."""
        cleaned = tuple(opt.strip() for opt in options if opt and opt.strip())
        if not cleaned:
            return ""
        if lang.startswith("en"):
            if len(cleaned) == 1:
                return f"Should I call you {cleaned[0]}?"
            return f"Did you mean {cleaned[0]} or {cleaned[1]}?"
        if len(cleaned) == 1:
            return f"Обращаться как «{cleaned[0]}»?"
        # SED default «вы» (P3b) — never ship the informal «Имеешь в виду» ask.
        return f"Имеете в виду «{cleaned[0]}» или «{cleaned[1]}»?"


__all__ = [
    "AddressPreferenceDecision",
    "AddressPreferenceKind",
    "AddressPreferencePolicy",
]
