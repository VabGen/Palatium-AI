# tests/unit/test_memory_trust_stickiness.py

"""ADR 0008: ``trust`` is monotone in the safe direction (write-path rule).

The conflict branch used to take the incoming trust as-is. A re-save by any path that does
not stamp provenance (an extract retry, compaction, a plain ``put``) therefore demoted a
human-confirmed fact to ``inferred``: it lost the medium window (7 days instead of 30),
lost half its ranking score, and dropped out of the rewritten query. The rule now is:

* ``verified`` → anything that is not an explicit ``verified``/``quarantined`` keeps
  ``verified`` (the write lands, the provenance does not fall back);
* ``inferred → verified`` still happens, but only when the write carries the explicit axis;
* the blocked demotion is counted rather than raised — a benign re-save must not fail the
  turn.

The four combinations are pinned here against the in-memory port, which mirrors the
Postgres conflict branch (SQL-level proof lives in
``tests/integration/test_memory_postgres_retention.py``).
"""

from __future__ import annotations

import pytest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.types import MEMORY_TRUST_KEY, resolve_memory_trust
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_NS = ("user", "trust-user")
_KEY = "preference"


async def _put(port: InMemoryMemoryPort, value: dict[str, object]) -> dict[str, object]:
    await port.put(namespace=_NS, key=_KEY, value=value)
    stored = await port.get(namespace=_NS, key=_KEY)
    assert stored is not None
    return stored


def _preference(*, trust: str | None, text: str = "Предпочитает таблицы") -> dict[str, object]:
    value: dict[str, object] = {"kind": "preference", "text": text, "confidence": 0.9}
    if trust is not None:
        value[MEMORY_TRUST_KEY] = trust
    return value


@pytest.mark.asyncio()
async def test_verified_stays_verified() -> None:
    """Verified → verified: the ordinary, non-event case stays a non-event."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="verified"))
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust="verified", text="Предпочитает таблицы для повесток"))

    assert resolve_memory_trust(stored) == "verified"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before, "no demotion was attempted"


@pytest.mark.asyncio()
async def test_a_plain_resave_does_not_demote_verified() -> None:
    """Verified → no stamp (extract retry): the value lands, the trust does not fall."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="verified"))
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust=None, text="Предпочитает таблицы для повесток"))

    assert stored["text"] == "Предпочитает таблицы для повесток", "the write itself must not be dropped"
    assert resolve_memory_trust(stored) == "verified"
    assert stored[MEMORY_TRUST_KEY] == "verified", "the stored row must say verified, not rely on the caller"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before + 1


@pytest.mark.asyncio()
async def test_an_inferred_write_cannot_demote_verified() -> None:
    """Verified → inferred (a guess overwriting a confirmed fact): verified wins."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="verified"))
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust="inferred", text="Возможно, любит таблицы"))

    assert stored["text"] == "Возможно, любит таблицы"
    assert resolve_memory_trust(stored) == "verified"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before + 1


@pytest.mark.asyncio()
async def test_an_explicit_verified_write_promotes_inferred() -> None:
    """Inferred → verified: allowed, and only with the explicit axis (HITL «запомни…»)."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="inferred"))
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust="verified"))

    assert resolve_memory_trust(stored) == "verified"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before, "promotion is not a blocked demotion"


@pytest.mark.asyncio()
async def test_inferred_stays_inferred() -> None:
    """Inferred → inferred: nothing to reconcile, no counter movement."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="inferred"))
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust="inferred", text="Возможно, любит таблицы"))

    assert resolve_memory_trust(stored) == "inferred"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before


@pytest.mark.asyncio()
async def test_a_quarantine_is_never_washed_off_by_a_write() -> None:
    """Security axis: quarantine is not "inferred", so stickiness must not clear it."""
    port = InMemoryMemoryPort()
    await _put(port, _preference(trust="verified"))

    stored = await _put(port, _preference(trust="quarantined"))

    assert resolve_memory_trust(stored) == "quarantined", "a verified write must not un-quarantine a row"


@pytest.mark.asyncio()
async def test_an_explicit_write_flag_still_resolves_verified_without_a_stamp() -> None:
    """Legacy rows: ``explicit_write`` is the stamp, so they are protected too."""
    port = InMemoryMemoryPort()
    await port.put(namespace=_NS, key=_KEY, value={**_preference(trust=None), "explicit_write": True})
    before = agent_metrics.memory_trust_downgrade_blocked_count()

    stored = await _put(port, _preference(trust="inferred", text="Возможно, любит таблицы"))

    assert resolve_memory_trust(stored) == "verified"
    assert agent_metrics.memory_trust_downgrade_blocked_count() == before + 1
