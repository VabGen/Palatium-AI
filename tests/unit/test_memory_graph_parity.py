"""Recall parity medium vs graph — gate before Neo4j option A (fake ports)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.memory_recall import recall_for_thread
from palatium_ai.domain.graph.write_port import REDACTED_FACT_TEXT, GraphFactUpsert
from palatium_ai.domain.policies.memory_graph_parity import MemoryGraphParityPolicy
from palatium_ai.infrastructure.graph.in_memory_graph_write_port import InMemoryGraphWritePort

_USER = "parity-u1"
_THREAD = "parity-t1"
_SHARED = "User prefers short answers about tea"
_GRAPH_ONLY = "User name is Gennadiy"


class _FakeMediumPort:
    """Search returns the seeded rows regardless of query (parity looks at store contents)."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    async def search(self, *, namespace: tuple[str, ...], query: str, limit: int = 8) -> list[dict[str, object]]:
        _ = (namespace, query, limit)
        return list(self._rows)

    async def bump_access(self, *, namespace: tuple[str, ...], key: str) -> None:
        _ = (namespace, key)


def _medium_row(text: str, *, key: str) -> dict[str, object]:
    return {
        "text": text,
        "kind": "preference",
        "confidence": 0.95,
        "_score": 0.95,
        "_entry_key": key,
    }


async def _seed_graph(texts: tuple[str, ...]) -> InMemoryGraphWritePort:
    graph = InMemoryGraphWritePort()
    for index, text in enumerate(texts, start=1):
        await graph.upsert_fact(
            GraphFactUpsert(
                user_id=_USER,
                entry_key=f"k{index}",
                text=text,
                kind="preference",
                importance=0.95,
                confidence=0.95,
                thread_id=_THREAD,
                trust="verified",
            )
        )
    return graph


@pytest.mark.asyncio()
async def test_recall_parity_passes_when_medium_mirrors_graph() -> None:
    """Green gate for option A: every live graph text is also in medium."""
    medium = _FakeMediumPort([_medium_row(_SHARED, key="shared")])
    graph = await _seed_graph((_SHARED,))

    records = await graph.list_active_facts(user_id=_USER, limit=32, thread_id=_THREAD)
    MemoryGraphParityPolicy.assert_medium_covers_graph(
        medium_texts=[str(row["text"]) for row in medium._rows],
        graph_texts=[record.text for record in records],
    )

    with_graph = await recall_for_thread(
        medium,  # type: ignore[arg-type]
        thread_id=_THREAD,
        query="tea preferences",
        user_id=_USER,
        limit=8,
        min_confidence=0.7,
        graph_write=graph,
    )
    without_graph = await recall_for_thread(
        medium,  # type: ignore[arg-type]
        thread_id=_THREAD,
        query="tea preferences",
        user_id=_USER,
        limit=8,
        min_confidence=0.7,
        graph_write=None,
    )
    assert {hit.text for hit in with_graph.hits} == {hit.text for hit in without_graph.hits}
    assert not any(hit.source == "graph" for hit in with_graph.hits)


@pytest.mark.asyncio()
async def test_recall_parity_is_red_when_graph_has_exclusive_facts() -> None:
    """Red before disable: a graph-only statement would be lost under option A."""
    medium = _FakeMediumPort([_medium_row(_SHARED, key="shared")])
    graph = await _seed_graph((_SHARED, _GRAPH_ONLY))

    records = await graph.list_active_facts(user_id=_USER, limit=32, thread_id=_THREAD)
    with pytest.raises(AssertionError, match="graph-only facts block Neo4j disable"):
        MemoryGraphParityPolicy.assert_medium_covers_graph(
            medium_texts=[str(row["text"]) for row in medium._rows],
            graph_texts=[record.text for record in records],
        )

    only = MemoryGraphParityPolicy.graph_only_texts(
        medium_texts=[str(row["text"]) for row in medium._rows],
        graph_texts=[record.text for record in records],
    )
    assert _GRAPH_ONLY.lower() in only

    with_graph = await recall_for_thread(
        medium,  # type: ignore[arg-type]
        thread_id=_THREAD,
        query="who am I tea",
        user_id=_USER,
        limit=8,
        min_confidence=0.7,
        graph_write=graph,
    )
    assert _GRAPH_ONLY in {hit.text for hit in with_graph.hits if hit.source == "graph"}


def test_redacted_graph_text_does_not_count_as_graph_only() -> None:
    only = MemoryGraphParityPolicy.graph_only_texts(
        medium_texts=[_SHARED],
        graph_texts=[_SHARED, REDACTED_FACT_TEXT, "  "],
    )
    assert only == frozenset()
