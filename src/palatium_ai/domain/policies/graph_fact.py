# src/palatium_ai/domain/policies/graph_fact.py

"""Supersede / conflict policy for long-term MemoryFact (Wave M5 / ADR 0004)."""

from __future__ import annotations

from typing import Literal

from palatium_ai.domain.memory.types import MemoryTrust, coerce_memory_trust

GraphFactWriteAction = Literal["create", "refresh", "supersede", "blocked_pii"]


class GraphFactPolicy:
    """Pure decision: silent text overwrite is never allowed."""

    @staticmethod
    def decide_write(
        *,
        existing_text: str | None,
        new_text: str,
        contains_pii: bool,
    ) -> GraphFactWriteAction:
        """Choose create / refresh / supersede / blocked_pii for an active fact."""
        incoming = new_text.strip()
        if not incoming:
            msg = "new fact text must be non-empty"
            raise ValueError(msg)
        if existing_text is None:
            return "create"
        prior = existing_text.strip()
        if prior == incoming:
            return "refresh"
        # High-risk semantic flip on PII requires HITL — batch promote must not auto-flip.
        if contains_pii:
            return "blocked_pii"
        return "supersede"

    @staticmethod
    def resolve_trust(
        *,
        explicit: object,
        inherited: object,
    ) -> MemoryTrust:
        """Provenance for a graph write: explicit label, else the superseded fact's, else inferred.

        One rule for both adapters (in-memory and Neo4j), because a second copy of it would
        drift and the graph would report a different trust depending on the backend:

        * ``explicit`` is what the caller stated. ``inferred`` stated explicitly is a
          **demotion** and must be honoured (the 365-day ceiling in ADR 0008 demotes a fact
          in medium; the durable copy must not keep serving it as confirmed).
        * ``inherited`` is the trust of the fact being replaced. A supersede with no label
          keeps what the user confirmed — rewriting the text is not a re-confirmation, but
          it is not an accusation either.
        * Anything absent or outside the closed set falls to ``inferred``: an unrecognised
          string must never be able to *promote* a fact's trust.
        """
        return coerce_memory_trust(explicit) or coerce_memory_trust(inherited) or "inferred"
