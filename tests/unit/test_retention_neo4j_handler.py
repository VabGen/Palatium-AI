# tests/unit/test_retention_neo4j_handler.py

"""``neo4j_memory_fact`` retention: the policy class finally has an executor.

The audit found a class that only existed on paper — ``RetentionPolicy`` routed it to
``anonymize`` (``pii_then_grace_delete``) and ``ALL_RETENTION_CLASSES`` listed it, but no
handler was ever registered. These tests pin the shipped behaviour, both halves of the
policy, and the two ways the class must never lie:

* it is **PII only** — redacting every fact past ``graph_pii_days`` would erase memory, not
  retain it;
* with no graph it reports ``not_measured`` with the reason, never a quiet zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from palatium_ai.application.services.retention.windows import retention_windows_from_settings
from palatium_ai.core.config.settings import Settings
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.retention import DEFAULT_RETENTION_WINDOWS
from palatium_ai.infrastructure.graph.neo4j_graph_write_port import (
    REDACTED_FACT_TEXT,
    Neo4jGraphWritePort,
)
from palatium_ai.infrastructure.retention import Neo4jFactRetentionHandler
from palatium_ai.jobs.retention import _handlers_for

# Async tests carry the mark individually: the registration tests below are sync, and a
# module-level mark makes pytest-asyncio warn on them (``asyncio_mode = "strict"``).


@dataclass
class _FakeRetentionPort:
    """Records the cutoffs and answers with scripted counts."""

    due: int = 3
    redacted: int = 2
    deleted: int = 1
    closed: bool = False
    calls: list[tuple[str, datetime, int | None]] = field(default_factory=list)

    async def count_pii_due(self, *, cutoff: datetime) -> int:
        self.calls.append(("count", cutoff, None))
        return self.due

    async def redact_pii_due(self, *, cutoff: datetime, limit: int) -> int:
        self.calls.append(("redact", cutoff, limit))
        return self.redacted

    async def delete_redacted(self, *, cutoff: datetime, limit: int) -> int:
        self.calls.append(("delete", cutoff, limit))
        return self.deleted

    async def aclose(self) -> None:
        self.closed = True


def _handler(port: _FakeRetentionPort, *, days: int = 90, grace: int = 7) -> Neo4jFactRetentionHandler:
    windows = DEFAULT_RETENTION_WINDOWS.model_copy(
        update={"graph_pii_days": days, "anonymize_grace_days": grace, "batch_size": 10}
    )
    return Neo4jFactRetentionHandler(cast("Any", port), windows=windows)


def _close_to(actual: datetime, expected: datetime, *, seconds: int = 60) -> bool:
    return abs((actual - expected).total_seconds()) <= seconds


@pytest.mark.asyncio()
async def test_plan_counts_pii_due_and_reports_the_policy_action() -> None:
    port = _FakeRetentionPort(due=4)
    report = await _handler(port).plan(limit=10)

    assert report.retention_class == "neo4j_memory_fact"
    assert report.action == "anonymize"
    assert report.candidates == 4
    assert report.acted == 0
    assert "window_days=90" in report.detail
    assert "grace_days=7" in report.detail
    assert port.calls[0][0] == "count"
    assert _close_to(port.calls[0][1], datetime.now(UTC) - timedelta(days=90))


@pytest.mark.asyncio()
async def test_execute_redacts_due_then_deletes_past_grace() -> None:
    port = _FakeRetentionPort(due=5, redacted=3, deleted=2)
    report = await _handler(port).execute(limit=10)

    assert [call[0] for call in port.calls] == ["count", "redact", "delete"]
    # Both halves run in one pass: redaction first, deletion of what grace already matured.
    redact_cutoff = port.calls[1][1]
    delete_cutoff = port.calls[2][1]
    assert _close_to(redact_cutoff, datetime.now(UTC) - timedelta(days=90))
    assert _close_to(delete_cutoff, datetime.now(UTC) - timedelta(days=7))
    assert delete_cutoff > redact_cutoff  # grace window is shorter than the PII window

    assert report.candidates == 5
    assert report.acted == 5
    assert report.action == "anonymize"
    assert "redacted=3" in report.detail
    assert "deleted=2" in report.detail


@pytest.mark.asyncio()
async def test_execute_clamps_the_batch_to_the_configured_size() -> None:
    port = _FakeRetentionPort()
    await _handler(port).execute(limit=10_000)

    assert port.calls[1][2] == 10  # windows.batch_size, not the caller's limit
    assert port.calls[2][2] == 10


@pytest.mark.asyncio()
async def test_execute_publishes_both_counters() -> None:
    before_redacted = agent_metrics.memory_graph_redacted_count("retention")
    before_deleted = agent_metrics.memory_graph_retention_deleted_count()

    await _handler(_FakeRetentionPort(redacted=2, deleted=1)).execute(limit=10)

    assert agent_metrics.memory_graph_redacted_count("retention") == before_redacted + 2
    assert agent_metrics.memory_graph_retention_deleted_count() == before_deleted + 1


def test_redaction_reason_set_is_closed() -> None:
    """A typo must not mint a Prometheus series; an unknown reason folds into ``other``."""
    before_other = agent_metrics.memory_graph_redacted_count("other")
    agent_metrics.record_memory_graph_redacted(reason="retentoin", count=1)
    assert agent_metrics.memory_graph_redacted_count("other") == before_other + 1
    # A zero/negative count is not an event.
    before_retention = agent_metrics.memory_graph_redacted_count("retention")
    agent_metrics.record_memory_graph_redacted(reason="retention", count=0)
    agent_metrics.record_memory_graph_redacted(reason="retention", count=-3)
    assert agent_metrics.memory_graph_redacted_count("retention") == before_retention


# --- the adapter: Cypher shape and parameterisation -------------------------------


class _RecordingTransport:
    def __init__(self, *, rows: list[dict[str, object]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self._rows = rows if rows is not None else [{"n": 2}]

    async def run_write(self, *, cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        self.calls.append((cypher, dict(params)))
        return self._rows

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio()
async def test_redact_cypher_is_pii_scoped_parameterised_and_retires_the_node() -> None:
    transport = _RecordingTransport()
    port = Neo4jGraphWritePort(transport)
    cutoff = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    assert await port.redact_pii_due(cutoff=cutoff, limit=25) == 2

    cypher, params = transport.calls[0]
    assert "f.contains_pii = true" in cypher
    assert "f.redacted_at IS NULL" in cypher
    assert "datetime($cutoff)" in cypher
    # Retired, not merely unreadable: otherwise ``as_of`` serves "[redacted]".
    assert "f.expired_at = datetime()" in cypher
    assert params["limit"] == 25
    assert params["redacted_text"] == REDACTED_FACT_TEXT
    # No timestamp or user text is interpolated into the statement.
    assert "2026-01-02" not in cypher
    assert params["cutoff"] == "2026-01-02T03:04:05Z"


@pytest.mark.asyncio()
async def test_count_and_delete_cyphers_share_the_pii_scope() -> None:
    transport = _RecordingTransport()
    port = Neo4jGraphWritePort(transport)
    cutoff = datetime(2026, 1, 2, tzinfo=UTC)

    assert await port.count_pii_due(cutoff=cutoff) == 2
    assert await port.delete_redacted(cutoff=cutoff, limit=5) == 2

    count_cypher = transport.calls[0][0]
    delete_cypher = transport.calls[1][0]
    for cypher in (count_cypher, delete_cypher):
        assert "f.contains_pii = true" in cypher
    assert "f.redacted_at IS NOT NULL" in delete_cypher
    assert "DETACH DELETE" in delete_cypher
    assert transport.calls[1][1]["limit"] == 5


@pytest.mark.asyncio()
async def test_naive_cutoff_is_rejected_instead_of_assumed_utc() -> None:
    """A 3-hour silent offset would move the PII boundary: refuse, do not guess."""
    port = Neo4jGraphWritePort(_RecordingTransport())

    with pytest.raises(ValueError, match="timezone-aware"):
        await port.count_pii_due(cutoff=datetime(2026, 1, 2, tzinfo=None))


# --- registration ---------------------------------------------------------------


def test_handlers_for_registers_the_class_without_a_graph_as_not_measured() -> None:
    settings = Settings()
    handlers = _handlers_for(
        cast("Any", object()),
        retention_windows_from_settings(settings),
        blob_store=cast("Any", object()),
        settings=settings,
    )

    handler = handlers["neo4j_memory_fact"]
    assert handler.retention_class == "neo4j_memory_fact"
    assert type(handler).__name__ == "_NoGraphRetentionHandler"


@pytest.mark.asyncio()
async def test_no_graph_report_names_the_reason_instead_of_a_zero() -> None:
    settings = Settings()
    handlers = _handlers_for(
        cast("Any", object()),
        retention_windows_from_settings(settings),
        blob_store=cast("Any", object()),
        settings=settings,
    )

    report = await handlers["neo4j_memory_fact"].plan(limit=10)

    assert report.candidates == 0
    assert report.detail.startswith("not_measured:graph_backend=")
    assert "in_memory" in report.detail


def test_handlers_for_wires_the_real_handler_when_a_graph_port_exists() -> None:
    settings = Settings()
    port = _FakeRetentionPort()

    handlers = _handlers_for(
        cast("Any", object()),
        retention_windows_from_settings(settings),
        blob_store=cast("Any", object()),
        settings=settings,
        graph_retention=cast("Any", port),
    )

    assert isinstance(handlers["neo4j_memory_fact"], Neo4jFactRetentionHandler)
