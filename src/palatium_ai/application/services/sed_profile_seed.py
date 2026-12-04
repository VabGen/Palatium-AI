# src/palatium_ai/application/services/sed_profile_seed.py

"""Seed profile name parts + preferred_name from live SED ``/me`` after edms-exchange (I8).

Product addressing norm (P2a / N1): seed ``user.preferred_name`` from ``firstName``,
never from ``display_name`` (``LastName F.M.``). Name parts are stored as separate slots
for UX addressing and possessive disambiguation — not ACL.

Empty-slot only: never overwrite a name the user (or a prior SED seed) already set.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.application.services.memory_recall import load_profile
from palatium_ai.application.services.memory_write_service import MemoryWriteService
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.memory.profile_facts import ProfileSlot

if TYPE_CHECKING:
    from palatium_ai.domain.memory.ports import MemoryPort
    from palatium_ai.presentation.security.sed_identity import SedMeIdentity

logger = get_logger(__name__)

_SEED_SOURCE = "sed_employee_me"
_SEED_THREAD = "sed-exchange"

_NAME_PART_SLOTS: tuple[tuple[ProfileSlot, str], ...] = (
    ("user.first_name", "first_name"),
    ("user.middle_name", "middle_name"),
    ("user.last_name", "last_name"),
)


def _slot_value(identity: SedMeIdentity, attr: str) -> str:
    return str(getattr(identity, attr, None) or "").strip()


async def seed_preferred_name_from_sed(
    memory_port: MemoryPort | None,
    *,
    identity: SedMeIdentity,
) -> bool:
    """Write verified first/middle/last + preferred_name(=firstName) when slots are empty."""
    owner = (identity.user_id or "").strip()
    first = _slot_value(identity, "first_name")
    # Product SoT: addressing seed is the given name, not LastName F.M.
    preferred = first
    if memory_port is None or not owner:
        return False
    if not preferred and not any(_slot_value(identity, attr) for _, attr in _NAME_PART_SLOTS):
        return False

    profile = await load_profile(memory_port, user_id=owner)
    writer = MemoryWriteService(memory_port)
    wrote_any = False

    for slot, attr in _NAME_PART_SLOTS:
        value = _slot_value(identity, attr)
        if not value:
            continue
        existing = profile.for_slot(slot) if profile is not None else None
        if existing is not None and (existing.value or "").strip():
            continue
        stored = await writer.put_profile_slot(
            user_id=owner,
            thread_id=_SEED_THREAD,
            slot=slot,
            value=value,
            source=_SEED_SOURCE,
            trust="verified",
        )
        wrote_any = wrote_any or stored

    if preferred:
        existing_name = None if profile is None else (profile.usable_name or profile.unverified_name)
        if not (existing_name is not None and existing_name.strip()):
            stored = await writer.put_profile_slot(
                user_id=owner,
                thread_id=_SEED_THREAD,
                slot="user.preferred_name",
                value=preferred,
                source=_SEED_SOURCE,
                trust="verified",
            )
            if stored:
                logger.info("sed_profile.preferred_name_seeded", user_id=owner)
            wrote_any = wrote_any or stored

    return wrote_any


__all__ = ["seed_preferred_name_from_sed"]
