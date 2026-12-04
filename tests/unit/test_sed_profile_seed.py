# tests/unit/test_sed_profile_seed.py

"""SED /me → preferred_name seed (empty slot only)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.sed_profile_seed import seed_preferred_name_from_sed
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, profile_entry_key
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from palatium_ai.presentation.security.sed_identity import SedMeIdentity


def _identity(*, display: str = "Вабищевич Г.В.") -> SedMeIdentity:
    return SedMeIdentity(
        user_id="emp-1",
        org_id="org-1",
        first_name="Геннадий",
        last_name="Вабищевич",
        middle_name="Викторович",
        display_name=display,
    )


@pytest.mark.asyncio()
async def test_seed_writes_preferred_name_when_empty() -> None:
    memory = InMemoryMemoryPort()
    assert await seed_preferred_name_from_sed(memory, identity=_identity()) is True
    row = await memory.get(
        namespace=user_namespace("emp-1"),
        key=profile_entry_key("user.preferred_name"),
    )
    assert row is not None
    assert row.get("value") == "Геннадий"
    assert row.get(PROFILE_SLOT_KEY) == "user.preferred_name"
    first = await memory.get(
        namespace=user_namespace("emp-1"),
        key=profile_entry_key("user.first_name"),
    )
    assert first is not None
    assert first.get("value") == "Геннадий"


@pytest.mark.asyncio()
async def test_seed_skips_when_slot_already_set() -> None:
    memory = InMemoryMemoryPort()
    await memory.put(
        namespace=user_namespace("emp-1"),
        key=profile_entry_key("user.preferred_name"),
        value={
            "text": "user.preferred_name: Гена",
            "value": "Гена",
            PROFILE_SLOT_KEY: "user.preferred_name",
            "origin": "system",
            "trust": "verified",
            "user_id": "emp-1",
            "kind": "preference",
            "memory_type": "preference",
            "confidence": 1.0,
            "contains_pii": False,
        },
    )
    # preferred_name stays; empty name-part slots may still fill from /me (P2a).
    assert await seed_preferred_name_from_sed(memory, identity=_identity()) is True
    row = await memory.get(
        namespace=user_namespace("emp-1"),
        key=profile_entry_key("user.preferred_name"),
    )
    assert row is not None
    assert row.get("value") == "Гена"
    first = await memory.get(
        namespace=user_namespace("emp-1"),
        key=profile_entry_key("user.first_name"),
    )
    assert first is not None
    assert first.get("value") == "Геннадий"


@pytest.mark.asyncio()
async def test_seed_noop_without_memory_or_name() -> None:
    assert await seed_preferred_name_from_sed(None, identity=_identity()) is False
    memory = InMemoryMemoryPort()
    blank = SedMeIdentity(
        user_id="emp-1",
        org_id="org-1",
        first_name=None,
        last_name=None,
        middle_name=None,
        display_name=None,
    )
    assert await seed_preferred_name_from_sed(memory, identity=blank) is False
