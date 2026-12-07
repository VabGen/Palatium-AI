# src/palatium_ai/domain/policies/identity_ask.py

"""Which profile slot(s) an ``identity_question`` asks for (I8).

Intent owns the language axis (ADR 0020): it emits a closed ``identity_ask_axis``
label. This policy only maps that label onto one or more ``ProfileSlot`` values.
Regex over user text is forbidden here (055) — a location ask that Intent labeled
``name`` is an Intent defect, not something a phrase list can paper over.

``name_and_location`` covers a compound ask. Unlabeled ``identity_question`` stays
``none`` (fail-closed): the renderer must not guess the name slot.
"""

from __future__ import annotations

from typing import Literal

from palatium_ai.domain.memory.profile_facts import ProfileSlot
from palatium_ai.domain.types.axes import IdentityAskAxisKind

IdentityAskAxis = Literal["name", "location", "name_and_location", "none"]

_NAME: ProfileSlot = "user.preferred_name"
_LOCATION: ProfileSlot = "user.location"

#: Stable render order for multi-slot cards.
_SLOT_ORDER: tuple[ProfileSlot, ...] = (_NAME, _LOCATION)

_AXIS_TO_SLOTS: dict[IdentityAskAxis, frozenset[ProfileSlot]] = {
    "name": frozenset({_NAME}),
    "location": frozenset({_LOCATION}),
    "name_and_location": frozenset({_NAME, _LOCATION}),
    "none": frozenset(),
}


class IdentityAskPolicy:
    """Pure policy: closed Intent axis → profile slot set (no user-NL scan)."""

    @classmethod
    def axis(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> IdentityAskAxis:
        """Normalize Intent's closed label for the renderer.

        ``location`` / ``name`` / ``name_and_location`` stay. Everything else
        (``none``, absent, unknown) is ``none`` — never invent a name ask.
        """
        _ = cls
        if identity_ask_axis == "location":
            return "location"
        if identity_ask_axis == "name":
            return "name"
        if identity_ask_axis == "name_and_location":
            return "name_and_location"
        return "none"

    @classmethod
    def slots(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> frozenset[ProfileSlot]:
        """Profile slots the identity card must answer (may be empty)."""
        return _AXIS_TO_SLOTS[cls.axis(identity_ask_axis)]

    @classmethod
    def ordered_slots(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> tuple[ProfileSlot, ...]:
        """Slots in stable card order (name, then location)."""
        wanted = cls.slots(identity_ask_axis)
        return tuple(slot for slot in _SLOT_ORDER if slot in wanted)

    @classmethod
    def slot(cls, identity_ask_axis: IdentityAskAxisKind | str | None) -> ProfileSlot | None:
        """Single slot when the axis names exactly one; else ``None``."""
        ordered = cls.ordered_slots(identity_ask_axis)
        if len(ordered) == 1:
            return ordered[0]
        return None

    @classmethod
    def axis_for_slot(cls, slot: ProfileSlot | str | None) -> IdentityAskAxisKind:
        """Map a captured profile slot back to a closed Intent axis (confirm path)."""
        _ = cls
        if slot == _LOCATION:
            return "location"
        if slot == _NAME:
            return "name"
        return "none"

    @classmethod
    def coerce_for_task(
        cls,
        *,
        task_kind: str,
        identity_ask_axis: IdentityAskAxisKind | str | None,
    ) -> IdentityAskAxisKind:
        """Keep the axis only on ``identity_question``; otherwise force ``none``.

        Unlabeled identity stays ``none`` (fail-closed) — historical default-to-name
        made every follow-up answer «Тебя зовут …» (alive A+B).
        """
        _ = cls
        if task_kind != "identity_question":
            return "none"
        if identity_ask_axis == "location":
            return "location"
        if identity_ask_axis == "name":
            return "name"
        if identity_ask_axis == "name_and_location":
            return "name_and_location"
        return "none"


__all__ = ["IdentityAskAxis", "IdentityAskPolicy"]
