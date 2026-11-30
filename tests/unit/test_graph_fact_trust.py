# tests/unit/test_graph_fact_trust.py

"""Provenance in L4: written, inherited and read back (ADR 0008 / plan §16 «провенанс в графе»).

Before this, ``GraphFactRecord`` carried no trust, so every graph hit arrived at recall as
``inferred`` and couldn't shape a rewritten ask. The failure that would matter in the other
direction is worse: a graph fact must not be able to *claim* trust it never received. So the
tests cover both halves — the label travels, and the absence of a label stays ``inferred``.
"""

from __future__ import annotations

import pytest

from pydantic import ValidationError

from palatium_ai.application.services.memory_recall import recall_for_thread
from palatium_ai.domain.graph.write_port import GraphFactUpsert
from palatium_ai.domain.memory.types import MemoryTrust
from palatium_ai.domain.policies.graph_fact import GraphFactPolicy
from palatium_ai.infrastructure.graph.in_memory_graph_write_port import InMemoryGraphWritePort

_USER = "u-provenance"
_KEY = "office"


def _command(
    text: str,
    *,
    trust: MemoryTrust | None = None,
    entry_key: str = _KEY,
) -> GraphFactUpsert:
    return GraphFactUpsert(
        user_id=_USER,
        entry_key=entry_key,
        text=text,
        kind="fact",
        importance=0.9,
        confidence=0.95,
        trust=trust,
    )


async def _active_trust(graph: InMemoryGraphWritePort) -> MemoryTrust:
    record = graph.get_active_fact(user_id=_USER, entry_key=_KEY)
    assert record is not None
    return record.trust


# --- write rule (one rule, both adapters) ---------------------------------------------


def test_an_unlabelled_write_is_inferred() -> None:
    """No provenance claim means the lowest trust, not "trusted by default"."""
    assert GraphFactPolicy.resolve_trust(explicit=None, inherited=None) == "inferred"
    assert GraphFactPolicy.resolve_trust(explicit="", inherited=None) == "inferred"


def test_an_explicit_label_wins_over_inheritance() -> None:
    """An explicit ``inferred`` is a demotion (the 365-day ceiling), not a missing value."""
    assert GraphFactPolicy.resolve_trust(explicit="inferred", inherited="verified") == "inferred"


def test_an_unlabelled_supersede_inherits_what_the_user_confirmed() -> None:
    """Rewriting the text is not a re-confirmation — but it is not an accusation either."""
    assert GraphFactPolicy.resolve_trust(explicit=None, inherited="verified") == "verified"


def test_an_unrecognised_value_never_promotes() -> None:
    """A typo must not be able to upgrade: unknown explicit falls through, unknown inherited dies."""
    assert GraphFactPolicy.resolve_trust(explicit="VERIFIED!", inherited="verified") == "verified"
    assert GraphFactPolicy.resolve_trust(explicit="trusted", inherited="not-a-trust") == "inferred"


# --- in-memory adapter ----------------------------------------------------------------


@pytest.mark.asyncio()
async def test_a_verified_write_is_stored_verbatim() -> None:
    graph = InMemoryGraphWritePort()

    await graph.upsert_fact(_command("Офис в Минске", trust="verified"))

    assert await _active_trust(graph) == "verified"


@pytest.mark.asyncio()
async def test_an_unlabelled_create_lands_as_inferred() -> None:
    graph = InMemoryGraphWritePort()

    await graph.upsert_fact(_command("Офис в Минске"))

    assert await _active_trust(graph) == "inferred"


@pytest.mark.asyncio()
async def test_a_supersede_inherits_the_replaced_fact_trust() -> None:
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(_command("Офис в Минске", trust="verified"))

    await graph.upsert_fact(_command("Офис переехал в Гомель"))

    assert await _active_trust(graph) == "verified"


@pytest.mark.asyncio()
async def test_a_supersede_with_an_explicit_label_demotes() -> None:
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(_command("Офис в Минске", trust="verified"))

    await graph.upsert_fact(_command("Офис переехал в Гомель", trust="inferred"))

    assert await _active_trust(graph) == "inferred"


@pytest.mark.asyncio()
async def test_a_refresh_without_a_label_keeps_the_stored_trust() -> None:
    """Same text re-saved by an unlabelled caller is not evidence either way."""
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(_command("Офис в Минске", trust="verified"))

    await graph.upsert_fact(_command("Офис в Минске"))

    assert await _active_trust(graph) == "verified"


@pytest.mark.asyncio()
async def test_a_refresh_with_an_explicit_label_applies_it() -> None:
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(_command("Офис в Минске", trust="verified"))

    await graph.upsert_fact(_command("Офис в Минске", trust="inferred"))

    assert await _active_trust(graph) == "inferred"


def test_the_write_model_rejects_a_value_outside_the_closed_set() -> None:
    """The closed set is enforced at the edge, so a typo cannot reach Cypher at all."""
    with pytest.raises(ValidationError):
        GraphFactUpsert(user_id="u1", entry_key="k", text="fact", trust="trusted")  # type: ignore[arg-type]


# --- read back into recall ------------------------------------------------------------


async def _recall(graph: InMemoryGraphWritePort):
    return await recall_for_thread(
        None,
        thread_id="th-provenance",
        query="как меня зовут",
        user_id=_USER,
        graph_write=graph,
    )


@pytest.mark.asyncio()
async def test_a_verified_graph_fact_reaches_the_rewrite_view() -> None:
    """The point of the whole seam: a confirmed L4 fact may shape the query."""
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(
        GraphFactUpsert(
            user_id=_USER,
            entry_key="name",
            text="Обращайся ко мне по имени Алексей",
            kind="preference",
            importance=0.9,
            confidence=0.95,
            trust="verified",
        )
    )

    bundle = await _recall(graph)

    assert "Обращайся ко мне по имени Алексей" in bundle.rewrite_hint_texts
    assert bundle.rewrite_dropped_hint_sources == ()


@pytest.mark.asyncio()
async def test_an_inferred_graph_fact_stays_a_hint_and_is_counted_as_debt() -> None:
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(
        GraphFactUpsert(
            user_id=_USER,
            entry_key="name",
            text="Обращайся ко мне по имени Алексей",
            kind="preference",
            importance=0.9,
            confidence=0.95,
        )
    )

    bundle = await _recall(graph)

    assert "Обращайся ко мне по имени Алексей" in bundle.hint_texts
    assert bundle.rewrite_hint_texts == ()
    assert bundle.rewrite_dropped_hint_sources == ("graph",)


@pytest.mark.asyncio()
async def test_a_quarantined_graph_fact_never_enters_the_hits() -> None:
    """ADR 0008 §3: quarantined is excluded on hot-path recall, L4 included."""
    graph = InMemoryGraphWritePort()
    await graph.upsert_fact(
        GraphFactUpsert(
            user_id=_USER,
            entry_key="name",
            text="Обращайся ко мне по имени Алексей",
            kind="preference",
            importance=0.9,
            confidence=0.95,
            trust="quarantined",
        )
    )

    bundle = await _recall(graph)

    assert bundle.hits == ()
