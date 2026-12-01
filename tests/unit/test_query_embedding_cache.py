# tests/unit/test_query_embedding_cache.py

"""One embedding per (user, question): the three namespaces share the vector (2026-11-30).

A turn retrieves from ``user`` / ``thread`` / ``org`` with the same question, and each
``MemoryPort.search`` used to call the embedding provider on its own — three identical
requests for one question. The cache is a pure-function memo, not a staleness trade-off:
the same text has the same vector, so a hit is the answer the provider would return.
"""

from __future__ import annotations

import asyncio

import pytest

from palatium_ai.infrastructure.memory.query_embedding_cache import QueryEmbeddingCache


class _CountingEmbedder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(text)), 1.0, 2.0] for text in texts]


class _EmptyEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        _ = texts
        return []


@pytest.mark.asyncio()
async def test_three_namespace_searches_embed_the_question_once() -> None:
    cache = QueryEmbeddingCache()
    embedder = _CountingEmbedder()

    vectors = [await cache.vector_for(user_id="u1", query="условия аренды", embedder=embedder) for _ in range(3)]

    assert len(embedder.calls) == 1, "one question must not be embedded per namespace"
    assert vectors[0] == vectors[1] == vectors[2]
    assert cache.hits == 2
    assert cache.misses == 1


@pytest.mark.asyncio()
async def test_another_user_never_reuses_the_vector() -> None:
    """The key carries ``user_id``: identical text from another tenant is another request."""
    cache = QueryEmbeddingCache()
    embedder = _CountingEmbedder()

    await cache.vector_for(user_id="u1", query="условия аренды", embedder=embedder)
    await cache.vector_for(user_id="u2", query="условия аренды", embedder=embedder)

    assert len(embedder.calls) == 2


@pytest.mark.asyncio()
async def test_concurrent_searches_of_one_turn_embed_once() -> None:
    """The three namespace searches of a turn run in parallel in some callers."""
    cache = QueryEmbeddingCache()
    embedder = _CountingEmbedder()

    await asyncio.gather(*(cache.vector_for(user_id="u1", query="условия аренды", embedder=embedder) for _ in range(3)))

    assert len(embedder.calls) == 1


@pytest.mark.asyncio()
async def test_an_empty_query_never_reaches_the_provider() -> None:
    cache = QueryEmbeddingCache()
    embedder = _CountingEmbedder()

    assert await cache.vector_for(user_id="u1", query="   ", embedder=embedder) is None
    assert embedder.calls == []


@pytest.mark.asyncio()
async def test_an_empty_provider_answer_is_not_cached() -> None:
    """No vector is not a vector: caching ``[]`` would hide a transient provider failure."""
    cache = QueryEmbeddingCache()

    assert await cache.vector_for(user_id="u1", query="условия аренды", embedder=_EmptyEmbedder()) is None
    assert cache.hits == 0
    assert cache.misses == 1


@pytest.mark.asyncio()
async def test_the_cache_is_bounded() -> None:
    cache = QueryEmbeddingCache(max_entries=2)
    embedder = _CountingEmbedder()

    for query in ("a", "b", "c"):
        await cache.vector_for(user_id="u1", query=query, embedder=embedder)

    assert len(cache._vectors) == 2
