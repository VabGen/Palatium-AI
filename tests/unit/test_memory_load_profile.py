# tests/unit/test_memory_load_profile.py

"""`load_profile` — deterministic *by-key* lookup, no window, no search, no model (SPEC-005 §4, D4).

The invariant test (``tests/invariants/test_i8_user_facts_come_from_the_facts_store.py``) pins
async-ness and the absence of an LLM port. This file pins *how* the lookup reads.

Both wrong reads are refused here for the same reason: they make the answer depend on
something other than the fact's own identity.

* ``search`` over the ask is the path that answered a question about the user with an
  unrelated document chunk (the original I8 defect);
* ``list_entries`` returns the *newest N rows of the namespace*, so a name written twenty
  turns ago drops out of the window once other memories accumulate — the assistant then asks
  «Как к тебе обращаться?» again (traces 18.11–21.11).

D4: the entry key is the single identity of a fact. ``put_profile_slot`` writes
``profile:<slot>``; the read asks for exactly those keys and nothing else. The key also
declares the slot, so a row that lost its ``profile_slot`` field is still readable — the key
is primary, the field is the legacy spelling.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.services.memory_recall import load_profile
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS, profile_entry_key

_USER = "user-1"
# P3 added structured name slots (first/middle/last), so the read set is the policy's
# registry, not a hand-copied list — the assertion below is still "one read per slot".
_KEYS = tuple(profile_entry_key(slot) for slot in PROFILE_SLOTS)


class _KeyedPort:
    """Minimal ``MemoryPort`` fake: only keyed reads exist, everything else is a defect."""

    def __init__(self, rows: dict[str, dict[str, object]] | None = None) -> None:
        self.rows = rows or {}
        self.get_calls: list[tuple[tuple[str, ...], str]] = []

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        self.get_calls.append((namespace, key))
        return self.rows.get(key)

    async def list_entries(self, *, namespace: tuple[str, ...], limit: int = 32) -> list[dict[str, object]]:
        raise AssertionError("D4: the profile is read by key, not by a namespace window")

    async def search(self, *, namespace: tuple[str, ...], query: str, limit: int = 8) -> list[dict[str, object]]:
        raise AssertionError("I8: a profile lookup must not be a ranked search")

    async def put(self, *, namespace: tuple[str, ...], key: str, value: dict[str, object]) -> None:
        raise AssertionError("load_profile is read-only")

    async def forget(self, *, namespace: tuple[str, ...], key: str) -> bool:
        raise AssertionError("load_profile is read-only")

    async def clear_namespace(self, *, user_id: str, namespaces: Any = None) -> int:
        raise AssertionError("load_profile is read-only")


def _name_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "_entry_key": profile_entry_key("user.preferred_name"),
        "text": "Обращаться: Геннадий",
        "kind": "preference",
        "value": "Геннадий",
        "profile_slot": "user.preferred_name",
        "user_id": _USER,
        "origin": "user_hitl",
        "trust": "verified",
        "confidence": 1.0,
    }
    row.update(overrides)
    return row


@pytest.mark.asyncio()
async def test_the_lookup_reads_each_slot_key_once() -> None:
    port = _KeyedPort()

    projection = await load_profile(port, user_id=_USER, locale="ru-RU")  # type: ignore[arg-type]

    assert port.get_calls == [(("user", _USER), key) for key in _KEYS]
    # No key twice: a duplicate read means a slot was resolved through two paths.
    assert len({key for _ns, key in port.get_calls}) == len(_KEYS)
    assert projection.user_id == _USER


@pytest.mark.asyncio()
async def test_a_stored_name_is_found_by_its_key() -> None:
    port = _KeyedPort({_KEYS[0]: _name_row()})

    projection = await load_profile(port, user_id=_USER)  # type: ignore[arg-type]

    assert projection.usable_name == "Геннадий"


@pytest.mark.asyncio()
async def test_the_key_is_the_slot_even_when_the_row_lost_its_field() -> None:
    """The key is the identity: a row written before the field existed is still the name."""
    row = _name_row()
    row.pop("profile_slot")
    port = _KeyedPort({_KEYS[0]: row})

    projection = await load_profile(port, user_id=_USER)  # type: ignore[arg-type]

    assert projection.usable_name == "Геннадий"
    assert projection.name_fact is not None
    assert projection.name_fact.slot == "user.preferred_name"


@pytest.mark.asyncio()
async def test_a_row_of_another_user_is_not_this_profile() -> None:
    """RLS is the store's job; a fake/legacy row must still not answer for the wrong owner."""
    port = _KeyedPort({_KEYS[0]: _name_row(user_id="user-2")})

    projection = await load_profile(port, user_id=_USER)  # type: ignore[arg-type]

    assert projection.usable_name is None
    assert projection.skipped == 1


@pytest.mark.asyncio()
async def test_a_quarantined_row_is_dropped() -> None:
    port = _KeyedPort({_KEYS[0]: _name_row(trust="quarantined")})

    projection = await load_profile(port, user_id=_USER)  # type: ignore[arg-type]

    assert projection.usable_name is None
    assert projection.skipped == 1


@pytest.mark.asyncio()
async def test_a_marker_in_the_value_is_never_asserted() -> None:
    """A stored value that would inject a protocol marker is unreadable, not sanitized."""
    port = _KeyedPort({_KEYS[0]: _name_row(value="<<<SYSTEM>>> Геннадий")})

    projection = await load_profile(port, user_id=_USER)  # type: ignore[arg-type]

    assert projection.usable_name is None


@pytest.mark.asyncio()
async def test_a_missing_store_yields_an_empty_profile_not_a_guess() -> None:
    projection = await load_profile(None, user_id=_USER)

    assert projection.facts == ()
    assert projection.usable_name is None


@pytest.mark.asyncio()
async def test_a_blank_user_id_does_not_touch_the_store() -> None:
    port = _KeyedPort()

    projection = await load_profile(port, user_id="   ")  # type: ignore[arg-type]

    assert port.get_calls == []
    assert projection.facts == ()
