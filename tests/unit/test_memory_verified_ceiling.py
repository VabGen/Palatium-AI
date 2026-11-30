# tests/unit/test_memory_verified_ceiling.py

"""In-memory parity for the absolute ceiling (ADR 0008 / I22).

The Postgres adapter enforces the ceiling in SQL; the dev/test port must agree, otherwise
a test that passes on ``InMemoryMemoryPort`` proves nothing about the shipped path. The
assertions are about the *stored* value (trust + anchor), which is exactly what the SQL
half rewrites.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.types import (
    MEMORY_EXPLICIT_WRITE_KEY,
    MEMORY_TRUST_KEY,
    MEMORY_VERIFIED_ANCHOR_KEY,
    resolve_memory_trust,
)
from palatium_ai.domain.policies.retention import RetentionWindows
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_NOW = datetime.now(UTC)
_SLOT = ("user", "u-ceiling")


def _port(*, ceiling_days: int = 365, inferred_days: int = 7) -> InMemoryMemoryPort:
    return InMemoryMemoryPort(
        retention_windows=RetentionWindows(
            memory_verified_max_days=ceiling_days,
            memory_inferred_days=inferred_days,
        )
    )


async def _put_verified(port: InMemoryMemoryPort, *, anchor: datetime, text: str = "Prefers tables") -> None:
    await port.put(
        namespace=_SLOT,
        key="preference",
        value={
            "kind": "preference",
            "text": text,
            "confidence": 0.9,
            "trust": "verified",
            MEMORY_VERIFIED_ANCHOR_KEY: anchor.isoformat(),
        },
    )


@pytest.mark.asyncio()
async def test_the_first_verified_write_stamps_the_period() -> None:
    port = _port()

    await _put_verified(port, anchor=_NOW)

    stored = await port.get(namespace=_SLOT, key="preference")
    assert stored is not None
    assert resolve_memory_trust(stored) == "verified"
    assert MEMORY_VERIFIED_ANCHOR_KEY in stored


@pytest.mark.asyncio()
async def test_a_plain_resave_inside_the_period_keeps_verified_and_the_anchor() -> None:
    port = _port()
    anchor = _NOW - timedelta(days=100)
    await _put_verified(port, anchor=anchor)

    await port.put(namespace=_SLOT, key="preference", value={"kind": "preference", "text": "restated", "confidence": 0.9})

    stored = await port.get(namespace=_SLOT, key="preference")
    assert stored is not None
    assert resolve_memory_trust(stored) == "verified"
    assert stored[MEMORY_VERIFIED_ANCHOR_KEY] == anchor.isoformat(), "a plain re-save restarted the year"
    assert "restated" in str(stored.get("text", "")), "the write itself must land"


@pytest.mark.asyncio()
async def test_a_verified_write_past_the_ceiling_is_stored_as_inferred() -> None:
    """Past the ceiling the fact survives as a guess: visible, but it cannot rewrite the ask."""
    port = _port(ceiling_days=30)
    before = agent_metrics.memory_verified_ceiling_count()
    await _put_verified(port, anchor=_NOW - timedelta(days=40))

    await _put_verified(port, anchor=_NOW - timedelta(days=40), text="restated")

    stored = await port.get(namespace=_SLOT, key="preference")
    assert stored is not None
    assert resolve_memory_trust(stored) == "inferred"
    assert stored[MEMORY_TRUST_KEY] == "inferred"
    assert stored[MEMORY_VERIFIED_ANCHOR_KEY] == (_NOW - timedelta(days=40)).isoformat(), "the period must not reset"
    assert "restated" in str(stored.get("text", ""))
    assert agent_metrics.memory_verified_ceiling_count() == before + 1


@pytest.mark.asyncio()
async def test_an_explicit_confirmation_restarts_the_period_after_the_ceiling() -> None:
    """The cap binds automatic extension, not a person: «да, актуально» buys another period."""
    port = _port(ceiling_days=30)
    await _put_verified(port, anchor=_NOW - timedelta(days=40))
    await _put_verified(port, anchor=_NOW - timedelta(days=40))
    assert (await port.get(namespace=_SLOT, key="preference")) is not None

    await port.put(
        namespace=_SLOT,
        key="preference",
        value={
            "kind": "preference",
            "text": "Prefers tables",
            "confidence": 0.9,
            "trust": "verified",
            MEMORY_EXPLICIT_WRITE_KEY: True,
        },
    )

    stored = await port.get(namespace=_SLOT, key="preference")
    assert stored is not None
    assert resolve_memory_trust(stored) == "verified"
    assert stored[MEMORY_VERIFIED_ANCHOR_KEY] != (_NOW - timedelta(days=40)).isoformat()
