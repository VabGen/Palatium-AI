# src/palatium_ai/domain/graph/write_port.py

"""Graph write port — bi-temporal long-term facts (060 promote; Wave M5)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field

from palatium_ai.domain.memory.types import MemoryTrust


class GraphFactUpsert(BaseModel):
    """One durable fact/entity for Neo4j (or in-memory stub)."""

    model_config = {"frozen": True}

    user_id: str = Field(min_length=1, max_length=128)
    entry_key: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="fact", max_length=32)
    importance: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_namespace: tuple[str, ...] = ()
    thread_id: str = Field(default="", max_length=128)
    source_type: str = Field(default="promote", max_length=32)
    contains_pii: bool = False
    valid_at: datetime | None = None
    #: Provenance (ADR 0008). ``None`` means *no label* — the adapter then inherits the
    #: trust of the fact this one supersedes (and falls back to ``inferred`` on create).
    #: An explicit value always wins, including an explicit ``inferred`` (a demotion).
    trust: MemoryTrust | None = None


class GraphFactRecord(BaseModel):
    """Active or historical MemoryFact snapshot (read model for supersede / temporal)."""

    model_config = {"frozen": True}

    node_id: str
    user_id: str
    entry_key: str
    text: str
    kind: str = "fact"
    importance: float = 0.0
    confidence: float = 0.0
    version: int = 1
    source_type: str = "promote"
    contains_pii: bool = False
    valid_at: datetime | None = None
    created_at: datetime | None = None
    invalid_at: datetime | None = None
    expired_at: datetime | None = None
    superseded_by: str | None = None
    #: Provenance (ADR 0008). A node written before the field existed reads as
    #: ``inferred`` — an explicit «unconfirmed», not «not verified», so the fail-closed
    #: rules for rewriting the ask do not depend on the shape of a Neo4j response.
    trust: MemoryTrust = "inferred"


#: Marker stored in ``f.text`` when a fact is forgotten, cleared, or retention-redacted.
#: The text is replaced, never kept: an expired node with readable text is served by the
#: ``as_of`` Select (design §2.1). The marker is a constant, so no user text can be revived
#: by a mis-written read path.
REDACTED_FACT_TEXT = "[redacted]"


class GraphWritePort(Protocol):
    """Upsert / expire long-term graph facts; separate from read-only GraphPort."""

    async def upsert_fact(self, command: GraphFactUpsert) -> str:
        """Persist fact with supersede semantics; returns node id, or ``""`` if blocked."""
        ...

    async def expire_fact(self, *, user_id: str, entry_key: str) -> bool:
        """Fan-out forget/TTL: neutralise ``text`` and set ``expired_at`` on MemoryFact rows.

        Both halves are the contract: expiring without replacing ``f.text`` leaves the
        statement readable through the temporal Select, which is exactly what an approved
        forget/clear must prevent (design §2.1). The replacement is
        :data:`REDACTED_FACT_TEXT`, a constant — never user text.
        """
        ...

    async def bump_hebbian_on_entry(self, *, user_id: str, entry_key: str) -> float:
        """Reinforce Hebbian weight on the active fact; return new weight (0 if none).

        Kept as a capability, not a switch: no ranker reads the weight yet, so nothing in
        production calls this (M9 §9.2). Wiring it into Select changes the importance
        formula (060.2) and needs its own eval + design before a knob returns.
        """
        ...

    async def list_active_facts(
        self,
        *,
        user_id: str,
        limit: int = 8,
        as_of: datetime | None = None,
        thread_id: str | None = None,
    ) -> list[GraphFactRecord]:
        """Budgeted Select of active MemoryFact rows (Super Brain SB3 L4 fusion)."""
        ...
