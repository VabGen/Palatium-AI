# src/palatium_ai/domain/policies/memory_graph_parity.py

"""Gate for Neo4j option A: medium must cover every live graph fact text.

Long-term ``MemoryFact`` nodes are a promote mirror of ``memory.entries``. Disabling
Neo4j (``GRAPH_QUERY_BACKEND=in_memory``) is safe only when recall would not lose a
statement that exists solely in the graph. Redacted markers are ignored — they are
already erased for product purposes (060).
"""

from __future__ import annotations

from collections.abc import Iterable

from palatium_ai.domain.graph.write_port import REDACTED_FACT_TEXT


class MemoryGraphParityPolicy:
    """Pure set comparison: graph-only live texts block option A."""

    @staticmethod
    def normalize_live_text(text: str) -> str | None:
        """Return a comparable token, or ``None`` when the row is empty/redacted."""
        cleaned = text.strip().lower()
        if not cleaned or cleaned == REDACTED_FACT_TEXT.strip().lower():
            return None
        return cleaned

    @classmethod
    def graph_only_texts(
        cls,
        *,
        medium_texts: Iterable[str],
        graph_texts: Iterable[str],
    ) -> frozenset[str]:
        """Texts present in the graph view but absent from medium (casefold)."""
        medium = {token for text in medium_texts if (token := cls.normalize_live_text(text))}
        graph = {token for text in graph_texts if (token := cls.normalize_live_text(text))}
        return frozenset(graph - medium)

    @classmethod
    def assert_medium_covers_graph(
        cls,
        *,
        medium_texts: Iterable[str],
        graph_texts: Iterable[str],
    ) -> None:
        """Raise when disabling Neo4j would drop live graph-only facts."""
        only = cls.graph_only_texts(medium_texts=medium_texts, graph_texts=graph_texts)
        if only:
            msg = f"graph-only facts block Neo4j disable (option A): {sorted(only)}"
            raise AssertionError(msg)


__all__ = ["MemoryGraphParityPolicy"]
