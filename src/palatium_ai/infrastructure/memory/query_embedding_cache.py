# src/palatium_ai/infrastructure/memory/query_embedding_cache.py

"""One embedding per question, not one per namespace (live 2026-11-30).

A turn retrieves from three namespaces — ``user``, ``thread``, ``org`` — with the *same*
question. Each ``MemoryPort.search`` called the embedding provider on its own, so a single
question cost three identical requests: three latencies on the critical path and three
times the provider bill for a vector that is byte-identical.

The memo is sound rather than merely convenient: an embedding is a pure function of the
text, so a cached vector for the same text is the same answer the provider would return.
The bound keeps a long-lived process small; the key includes ``user_id`` so one tenant's
query text can never serve another's request.

Deliberately not a TTL cache: expiry would re-buy the same vector later in the turn while
adding nothing — determinism is the invalidation rule.
"""

from __future__ import annotations

import asyncio

from collections import OrderedDict
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from palatium_ai.domain.ports.embeddings import EmbeddingPort

#: 64 questions covers a turn's retrieval plus the turns a warm worker handles between
#: evictions; a vector is a few kB, so the ceiling is bounded memory, not a tuning knob.
_DEFAULT_MAX_ENTRIES: Final = 64


class QueryEmbeddingCache:
    """Bounded LRU of ``(user_id, query) → vector`` with in-flight de-duplication."""

    def __init__(self, *, max_entries: int = _DEFAULT_MAX_ENTRIES) -> None:
        self._max_entries = max(1, int(max_entries))
        self._vectors: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
        self._lock = asyncio.Lock()
        self.hits = 0
        self.misses = 0

    async def vector_for(
        self,
        *,
        user_id: str,
        query: str,
        embedder: EmbeddingPort,
    ) -> list[float] | None:
        """The query vector, embedded once per ``(user, query)`` within the process.

        A provider failure propagates: the caller already degrades to lexical search and
        must not receive a fabricated vector. An empty provider answer returns ``None``
        so the caller's existing "no embeddings" branch handles it.
        """
        key = (user_id, query.strip())
        if not key[1]:
            return None
        # The lock covers the provider call, not just the dict: two concurrent searches of
        # one turn would otherwise both miss and both embed — the exact duplication this
        # cache exists to remove.
        async with self._lock:
            cached = self._vectors.get(key)
            if cached is not None:
                self._vectors.move_to_end(key)
                self.hits += 1
                return cached
            self.misses += 1
        vectors = await embedder.embed([key[1]])
        if not vectors:
            return None
        vector = vectors[0]
        async with self._lock:
            self._vectors[key] = vector
            self._vectors.move_to_end(key)
            while len(self._vectors) > self._max_entries:
                self._vectors.popitem(last=False)
        return vector


__all__ = ["QueryEmbeddingCache"]
