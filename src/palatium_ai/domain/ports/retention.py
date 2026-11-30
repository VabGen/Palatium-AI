# src/palatium_ai/domain/ports/retention.py

"""Ports for retention class handlers (plans/global-retention.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field

from palatium_ai.domain.policies.retention import RetentionAction, RetentionClass


class RetentionClassReport(BaseModel, frozen=True):
    """Dry-run / execute counters for one retention class."""

    retention_class: RetentionClass
    action: RetentionAction
    candidates: int = Field(default=0, ge=0)
    acted: int = Field(default=0, ge=0)
    held: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    detail: str = ""


class RetentionClassHandler(Protocol):
    """One store adapter behind the orchestrator.

    ``retention_class`` is a property (not a mutable attribute): Protocol mutable
    attrs are invariant and basedpyright rejects concrete handlers that assign the
    field in ``__init__``. Orchestrator only reads the key for routing.
    """

    @property
    def retention_class(self) -> RetentionClass:
        """Stable RetentionClass key for this handler."""
        ...

    async def plan(self, *, limit: int) -> RetentionClassReport:
        """Count candidates without mutating."""
        ...

    async def execute(self, *, limit: int) -> RetentionClassReport:
        """Apply disposition for up to ``limit`` candidates."""
        ...


class GraphFactRetentionPort(Protocol):
    """Narrow graph surface for the ``neo4j_memory_fact`` retention class.

    The class lives beside the SQL handlers but needs a graph driver instead of a
    ``session_factory``, so it gets its own three-call port rather than a hand-built
    Cypher string inside the handler: the statements stay in the adapter that owns the
    ``MemoryFact`` schema, and tests can drive the handler with a fake.

    Selection is **PII only** (``contains_pii = true``), mirroring ``memory_pii`` in
    ``memory.retention_count_expired``: the shared clock (``created_at``) says *when*, not
    *which*. Redacting every fact older than ``graph_pii_days`` would not be retention, it
    would be deleting the product's long-term memory.

    ``redact_*`` sets ``expired_at = now`` as well as replacing the text: a redacted node
    that stayed active would keep surfacing as ``[redacted]`` in ``as_of`` answers.
    ``delete_*`` only removes nodes this class redacted, after the anonymize grace window.
    """

    async def count_pii_due(self, *, cutoff: datetime) -> int:
        """Count PII facts created at/ before ``cutoff`` that still carry text."""
        ...

    async def redact_pii_due(self, *, cutoff: datetime, limit: int) -> int:
        """Replace the text of up to ``limit`` due PII facts; return how many changed."""
        ...

    async def delete_redacted(self, *, cutoff: datetime, limit: int) -> int:
        """Delete up to ``limit`` PII facts redacted at/ before ``cutoff``; return the count."""
        ...

    async def aclose(self) -> None:
        """Release the graph driver this port owns (the retention CLI is a one-shot run)."""
        ...
