# src/palatium_ai/infrastructure/retention/neo4j_fact_handler.py

"""Retention for ``neo4j_memory_fact``: anonymize PII text, then delete after grace.

The class shipped in the policy long before it had an executor: ``RetentionPolicy.decide``
routed it to ``anonymize`` with reason ``pii_then_grace_delete`` and
``ALL_RETENTION_CLASSES`` listed it, but ``_handlers_for`` registered nothing, so the
orchestrator fell back to ``PolicySnapshotHandler`` and the class never touched the graph.

What the handler does, in the order the policy names:

1. ``plan`` — count PII facts (``contains_pii = true``) **created** at/before
   ``now - graph_pii_days``. Creation, not update, is the PII clock — the same pairing as
   ``memory_pii`` in ``memory.retention_count_expired``.
2. ``execute`` — redact up to a batch of them, then delete nodes redacted at/before
   ``now - anonymize_grace_days``. The second half runs in the same pass so a graph that
   stopped growing still completes the lifecycle; on a busy graph it lags one grace window
   behind, which is the intended meaning of "anonymize *then* delete".

Why PII only: the class name carries ``pii_then_grace_delete``, and redacting every fact
older than the window would be data loss dressed as retention. Nodes written before
``contains_pii`` existed read as ``false`` (``coalesce`` in the adapter) and are therefore
not touched — the alternative, treating "unknown" as PII, would anonymize the whole graph.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.retention import RetentionClass, RetentionPolicy, RetentionWindows
from palatium_ai.domain.ports.retention import RetentionClassReport

if TYPE_CHECKING:
    from palatium_ai.domain.ports.retention import GraphFactRetentionPort


class Neo4jFactRetentionHandler:
    """``neo4j_memory_fact``: redact due PII facts, then delete those past the grace window."""

    retention_class: RetentionClass = "neo4j_memory_fact"

    def __init__(self, port: GraphFactRetentionPort, *, windows: RetentionWindows) -> None:
        self._port = port
        self._windows = windows

    async def plan(self, *, limit: int) -> RetentionClassReport:
        cutoff = self._due_cutoff()
        candidates = await self._port.count_pii_due(cutoff=cutoff)
        decision = RetentionPolicy.decide(self.retention_class)
        return RetentionClassReport(
            retention_class=self.retention_class,
            action=decision.action,
            candidates=candidates,
            detail=(
                f"window_days={self._windows.graph_pii_days};"
                f"grace_days={self._windows.anonymize_grace_days};"
                f"cutoff={cutoff.isoformat()};batch_cap={limit}"
            ),
        )

    async def execute(self, *, limit: int) -> RetentionClassReport:
        batch = max(1, min(limit, self._windows.batch_size))
        due_cutoff = self._due_cutoff()
        candidates = await self._port.count_pii_due(cutoff=due_cutoff)
        redacted = await self._port.redact_pii_due(cutoff=due_cutoff, limit=batch)
        deleted = await self._port.delete_redacted(cutoff=self._grace_cutoff(), limit=batch)
        agent_metrics.record_memory_graph_redacted(reason="retention", count=redacted)
        agent_metrics.record_memory_graph_retention_deleted(count=deleted)
        return RetentionClassReport(
            retention_class=self.retention_class,
            action="anonymize",
            candidates=candidates,
            acted=redacted + deleted,
            detail=(
                f"window_days={self._windows.graph_pii_days};"
                f"grace_days={self._windows.anonymize_grace_days};"
                f"redacted={redacted};deleted={deleted};batch_cap={batch}"
            ),
        )

    def _due_cutoff(self) -> datetime:
        return datetime.now(UTC) - timedelta(days=self._windows.graph_pii_days)

    def _grace_cutoff(self) -> datetime:
        """Nodes redacted before this instant have served the anonymize grace window."""
        return datetime.now(UTC) - timedelta(days=self._windows.anonymize_grace_days)


__all__ = ["Neo4jFactRetentionHandler"]
