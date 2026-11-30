# tests/unit/test_scratchpad_ingress.py

"""Scratchpad ingress gate (020): a credential or PII pin is never stored, never served.

Live twins:
* ``tests/unit/test_repro_scratchpad_ingress.py`` — the audit repro, now green.
* ``tests/unit/test_session_scratchpad.py`` — the pad's own behaviour (merge, forget,
  supersede), unchanged by the gate.

The gate has two sides, and both are pinned here: ``save`` refuses to *store* a slot,
``load`` refuses to *serve* one that a pre-gate build already stored. Refusing only on
write would leave every legacy row re-injecting a credential into recall until the pad
happens to change.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from structlog.testing import capture_logs

from palatium_ai.application.services.session_scratchpad import (
    SCRATCHPAD_ENTRY_KEY,
    SessionScratchpadService,
)
from palatium_ai.domain.memory.namespaces import thread_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

pytestmark = pytest.mark.asyncio()

_USER = "ingress-user"
_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
_EMAIL = "ivan.petrov@example.com"
_CLEAN = "порт базы данных 5433"


async def _stored_blob(port: InMemoryMemoryPort, thread_id: str) -> str:
    raw = await port.get(namespace=thread_namespace(thread_id), key=SCRATCHPAD_ENTRY_KEY)
    return json.dumps(raw or {}, ensure_ascii=False)


def _secret_pad(thread_id: str) -> SessionScratchpad:
    return SessionScratchpad(
        thread_id=thread_id,
        slots=(
            ScratchpadSlot(key="u:cred", text=f"aws key {_AWS_KEY}"),
            ScratchpadSlot(key="u:port", text=_CLEAN),
        ),
    )


async def test_a_secret_pin_is_not_stored_and_clean_pins_survive() -> None:
    """The gate is per slot: a refused pin costs one note, not the whole pad."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    stored = await service.save(_secret_pad("t-secret"), user_id=_USER)

    assert _AWS_KEY not in await _stored_blob(port, "t-secret")
    assert [slot.text for slot in stored.slots] == [_CLEAN]
    assert [slot.text for slot in (await service.load(thread_id="t-secret", user_id=_USER)).slots] == [_CLEAN]


async def test_the_secret_is_dropped_rather_than_masked() -> None:
    """020 asks a durable write to stop, not to launder the value into a marker."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    await service.save(
        SessionScratchpad(thread_id="t-mask", slots=(ScratchpadSlot(key="u:cred", text=f"token {_AWS_KEY}"),)),
        user_id=_USER,
    )

    blob = await _stored_blob(port, "t-mask")
    assert _AWS_KEY not in blob
    assert "[REDACTED]" not in blob


async def test_a_pii_pin_is_not_stored() -> None:
    """The pad has no retention clock of its own, so PII is not cached; the shared gate counts it."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    stored = await service.save(
        SessionScratchpad(thread_id="t-pii", slots=(ScratchpadSlot(key="u:mail", text=f"contact {_EMAIL}"),)),
        user_id=_USER,
    )

    assert _EMAIL not in await _stored_blob(port, "t-pii")
    assert stored.slots == ()


async def test_the_stored_row_says_clean_instead_of_leaving_the_flag_absent() -> None:
    """Absent ``contains_pii`` used to mean "nobody asked"; every admitted slot passed the gate."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    await service.save(
        SessionScratchpad(thread_id="t-flag", slots=(ScratchpadSlot(key="u:port", text=_CLEAN),)),
        user_id=_USER,
    )

    raw = await port.get(namespace=thread_namespace("t-flag"), key=SCRATCHPAD_ENTRY_KEY)
    assert raw is not None
    assert raw["contains_pii"] is False


async def test_a_legacy_secret_pin_is_not_served() -> None:
    """A pad written before the gate existed must not keep injecting what we would not store."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=thread_namespace("t-legacy"),
        key=SCRATCHPAD_ENTRY_KEY,
        value={
            "thread_id": "t-legacy",
            "user_id": _USER,
            "slots_json": json.dumps(
                [
                    {"key": "u:cred", "text": f"aws key {_AWS_KEY}", "kind": "fact"},
                    {"key": "u:port", "text": _CLEAN, "kind": "fact"},
                ]
            ),
        },
    )
    service = SessionScratchpadService(port)

    pad = await service.load(thread_id="t-legacy", user_id=_USER)

    assert [slot.text for slot in pad.slots] == [_CLEAN]


async def test_a_legacy_secret_pin_heals_on_the_next_write() -> None:
    """The stored blob is rewritten without the refused slot, so the row stops holding it."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=thread_namespace("t-heal"),
        key=SCRATCHPAD_ENTRY_KEY,
        value={
            "thread_id": "t-heal",
            "user_id": _USER,
            "slots_json": json.dumps([{"key": "u:cred", "text": f"aws key {_AWS_KEY}", "kind": "fact"}]),
        },
    )
    service = SessionScratchpadService(port)

    loaded = await service.load(thread_id="t-heal", user_id=_USER)
    await service.save(loaded, user_id=_USER)

    assert _AWS_KEY not in await _stored_blob(port, "t-heal")


async def test_the_load_refusal_is_logged_without_the_users_words() -> None:
    """Operators need "the gate fired, rule X", not the pin's text or its key slug (020)."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=thread_namespace("t-log-load"),
        key=SCRATCHPAD_ENTRY_KEY,
        value={
            "thread_id": "t-log-load",
            "user_id": _USER,
            "slots_json": json.dumps([{"key": f"u:{_EMAIL}", "text": f"contact {_EMAIL}", "kind": "fact"}]),
        },
    )
    service = SessionScratchpadService(port)

    with capture_logs() as logs:
        await service.load(thread_id="t-log-load", user_id=_USER)

    refused = [entry for entry in logs if entry.get("event") == "session_scratchpad.slot_not_served"]
    assert len(refused) == 1
    assert refused[0]["rejected_pii"] == 1
    assert refused[0]["rejected_secret"] == 0
    assert _EMAIL not in json.dumps(logs, ensure_ascii=False, default=str)


async def test_the_save_refusal_is_logged_with_the_rule_but_not_the_value() -> None:
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    with capture_logs() as logs:
        await service.save(_secret_pad("t-log-save"), user_id=_USER)

    refused = [entry for entry in logs if entry.get("event") == "session_scratchpad.slot_rejected"]
    assert len(refused) == 1
    assert refused[0]["rejected_secret"] == 1
    assert refused[0]["secret_rules"] == ("aws_access_key",)
    rendered = json.dumps(logs, ensure_ascii=False, default=str)
    assert _AWS_KEY not in rendered
    assert "u:cred" not in rendered


async def test_refresh_from_dialog_never_returns_a_pin_it_refused() -> None:
    """The returned pad is what the caller injects into this turn — it cannot carry the secret."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)
    thread_id = "t-refresh"
    dialog = DialogTurnWindow(
        thread_id=thread_id,
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id=thread_id,
                role="user",
                content=f"запомни ключ {_AWS_KEY}",
                seq=0,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )

    pad = await service.refresh_from_dialog(thread_id=thread_id, dialog=dialog, user_id=_USER)

    assert _AWS_KEY not in json.dumps([slot.model_dump() for slot in pad.slots], ensure_ascii=False)
    assert _AWS_KEY not in await _stored_blob(port, thread_id)


async def test_clean_pins_are_unaffected_and_keep_pinning_recall() -> None:
    """Negative control: the gate must not turn the pad off for ordinary notes."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)

    stored = await service.save(
        SessionScratchpad(
            thread_id="t-clean",
            slots=(
                ScratchpadSlot(key="u:port", text=_CLEAN),
                ScratchpadSlot(key="u:dinner", text="Хочу на ужин утку", kind="preference"),
            ),
        ),
        user_id=_USER,
    )

    assert [slot.text for slot in stored.slots] == [_CLEAN, "Хочу на ужин утку"]
    loaded = await service.load(thread_id="t-clean", user_id=_USER)
    assert [slot.text for slot in loaded.slots] == [_CLEAN, "Хочу на ужин утку"]
    assert len(loaded.as_memory_hits()) == 2
