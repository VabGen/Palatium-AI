# src/palatium_ai/domain/policies/identity_ask.py

"""Which profile slot an ``identity_question`` asks for (I8).

Intent owns the language axis (ADR 0020): it emits a closed ``identity_ask_axis``
equal to one ``ProfileSlot`` (or ``none``). This policy maps that label onto a
single slot for the deterministic ``identity_reply`` card.

Narrow ``memory_lookup`` is admitted only when the slot is explicit **and**
confidence is high enough that the label is not a guess. Everything else
(unlabeled, compound legacy, low confidence, addressing, «что ты знаешь») is the
living writer path — never a canned «имя или место» menu.
"""

from __future__ import annotations

import re

from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS, ProfileSlot, coerce_profile_slot
from palatium_ai.domain.policies.clarification import CLARIFY_MIN_CONFIDENCE
from palatium_ai.domain.types.axes import IdentityAskAxis, IdentityAskAxisKind

#: Same floor as clarify (030.7): below it a slot label is a guess → living path.
IDENTITY_SLOT_MIN_CONFIDENCE = CLARIFY_MIN_CONFIDENCE

#: Checkpoint / log migration from the retired name|location|name_and_location wire.
_LEGACY_AXIS: dict[str, IdentityAskAxisKind] = {
    "name": "user.preferred_name",
    "location": "user.location",
    # Compound asks are no longer a deterministic multi-slot card → living path.
    "name_and_location": "none",
}

#: Language lexemes that ask for the *full* name rather than the addressing form.
#: Same kind of general wording rule as the addressing policy's «по имени»/«по фамилии»:
#: it selects which verified values to state, it never supplies a value itself.
_FULL_NAME_ASK = re.compile(
    r"(?:"
    r"полност\w*"
    r"|полн\w*\s+(?:им\w+|фио)"
    r"|фио\b"
    r"|full\s+name"
    r"|in\s+full"
    r")",
    re.IGNORECASE,
)


class IdentityAskPolicy:
    """Pure policy: closed Intent axis → one profile slot (or none)."""

    @classmethod
    def normalize(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> IdentityAskAxis:
        """Migrate legacy wire values and coerce unknowns to ``none``."""
        _ = cls
        if identity_ask_axis is None:
            return "none"
        raw = str(identity_ask_axis).strip()
        if raw in _LEGACY_AXIS:
            return _LEGACY_AXIS[raw]
        return coerce_profile_slot(raw) or "none"

    @classmethod
    def axis(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> IdentityAskAxis:
        """Normalize Intent's closed label for the renderer."""
        return cls.normalize(identity_ask_axis)

    @classmethod
    def slot(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> ProfileSlot | None:
        """Single profile slot when the axis names one; else ``None``."""
        normalized = cls.normalize(identity_ask_axis)
        if normalized == "none":
            return None
        return normalized

    @classmethod
    def slots(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> frozenset[ProfileSlot]:
        """At most one slot — compound cards are retired."""
        one = cls.slot(identity_ask_axis)
        return frozenset({one}) if one is not None else frozenset()

    @classmethod
    def ordered_slots(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> tuple[ProfileSlot, ...]:
        """Slots in PROFILE_SLOTS order (0 or 1)."""
        wanted = cls.slots(identity_ask_axis)
        return tuple(slot for slot in PROFILE_SLOTS if slot in wanted)

    @classmethod
    def asks_full_name(cls, user_text: str) -> bool:
        """True when the ask wants the full name, not the addressing form.

        «как меня зовут полностью» / «назови ФИО» select the composed SED name; the
        values themselves still come only from verified profile facts (I8).
        """
        return bool(_FULL_NAME_ASK.search(user_text or ""))

    @classmethod
    def axis_for_slot(cls, slot: ProfileSlot | str | None) -> IdentityAskAxis:
        """Map a captured profile slot back to the Intent axis (confirm path)."""
        _ = cls
        return coerce_profile_slot(slot) or "none"

    @classmethod
    def coerce_for_task(
        cls,
        *,
        task_kind: str,
        identity_ask_axis: IdentityAskAxisKind | str | None,
    ) -> IdentityAskAxis:
        """Keep a ProfileSlot axis only on ``identity_question``; otherwise ``none``."""
        if task_kind != "identity_question":
            return "none"
        return cls.normalize(identity_ask_axis)

    @classmethod
    def admits_memory_lookup(
        cls,
        *,
        task_kind: str,
        identity_ask_axis: IdentityAskAxisKind | str | None,
        confidence: float,
        min_confidence: float = IDENTITY_SLOT_MIN_CONFIDENCE,
        user_text: str = "",
    ) -> bool:
        """True only for an explicit slot ask that is confident enough for the card.

        ``user.org`` never owns EDMS self-identity asks («роли», «подразделение») —
        those are ``get_current_user``, not the org slot question (EVAL E2).
        """
        if task_kind != "identity_question":
            return False
        slot = cls.slot(identity_ask_axis)
        if slot is None:
            return False
        if slot == "user.org" and (user_text or "").strip():
            from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_self_identity

            if text_signals_edms_self_identity(user_text):
                return False
        return float(confidence) >= float(min_confidence)


__all__ = [
    "IDENTITY_SLOT_MIN_CONFIDENCE",
    "IdentityAskAxis",
    "IdentityAskPolicy",
]
