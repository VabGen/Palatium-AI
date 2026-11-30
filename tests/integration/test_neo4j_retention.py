# tests/integration/test_neo4j_retention.py

"""Opt-in: ``neo4j_memory_fact`` retention against a real graph.

Why this file exists at all — the unit tests drive a fake transport, which proves the
*shape* of the Cypher (PII predicate, parameterisation, ``expired_at``) but cannot prove it
is valid Cypher, that ``DETACH DELETE`` removes the ``SUPERSEDES`` edges, or that
``datetime($cutoff)`` compares against a stored ``created_at`` the way we assume. Those are
exactly the failures a live run finds and a fake cannot.

Skips unless ``GRAPHITI_NEO4J_URI`` / ``GRAPHITI_NEO4J_PASSWORD`` are set (the shared
``requires_neo4j`` fixture). Nothing here touches Postgres and nothing runs in PR CI.

The interesting invariant is the one a "delete everything old" implementation would break:
a **non-PII** fact of the same age survives, because ``graph_pii_days`` is the PII window,
not a global memory TTL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from palatium_ai.domain.graph.write_port import GraphFactUpsert
from palatium_ai.domain.policies.retention import DEFAULT_RETENTION_WINDOWS, RetentionWindows
from palatium_ai.infrastructure.graph.neo4j_graph_port import Neo4jDriverTransport
from palatium_ai.infrastructure.graph.neo4j_graph_write_port import (
    REDACTED_FACT_TEXT,
    Neo4jGraphWritePort,
)
from palatium_ai.infrastructure.retention import Neo4jFactRetentionHandler


def _windows(*, graph_pii_days: int, grace_days: int) -> RetentionWindows:
    return DEFAULT_RETENTION_WINDOWS.model_copy(
        update={"graph_pii_days": graph_pii_days, "anonymize_grace_days": grace_days, "batch_size": 50}
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_retention_redacts_pii_only_then_deletes_after_grace(
    requires_neo4j: tuple[str, str, str],
) -> None:
    uri, user, password = requires_neo4j
    transport = Neo4jDriverTransport(uri=uri, user=user, password=password)
    port = Neo4jGraphWritePort(transport)
    user_id = f"it-retention-{uuid4().hex[:12]}"
    aged = (datetime.now(UTC) - timedelta(days=30)).isoformat().replace("+00:00", "Z")

    try:
        pii_id = await port.upsert_fact(
            GraphFactUpsert(
                user_id=user_id,
                entry_key="pii-key",
                text="Call Alice at +79990000000 about the contract.",
                contains_pii=True,
                importance=0.5,
                confidence=0.9,
            )
        )
        plain_id = await port.upsert_fact(
            GraphFactUpsert(
                user_id=user_id,
                entry_key="plain-key",
                text="The project uses LangGraph.",
                contains_pii=False,
                importance=0.5,
                confidence=0.9,
            )
        )
        assert pii_id, "the PII fact must be created (an empty id means `blocked_pii`)"
        assert plain_id, "the non-PII fact must be created"

        # The port has no "backdate" method (and should not: ``created_at`` is the PII
        # clock). The test ages the two nodes directly so a 1-day window can see them.
        await transport.run_write(
            cypher=("MATCH (f:MemoryFact {user_id: $user_id}) SET f.created_at = datetime($aged) RETURN count(f) AS n"),
            params={"user_id": user_id, "aged": aged},
        )

        # --- anonymize half: PII only ------------------------------------------------
        handler = Neo4jFactRetentionHandler(port, windows=_windows(graph_pii_days=1, grace_days=1))
        plan = await handler.plan(limit=50)
        assert plan.candidates == 1, "only the PII fact is due; a non-PII fact is not retention"

        executed = await handler.execute(limit=50)
        assert "redacted=1" in executed.detail
        assert "deleted=0" in executed.detail, "the grace window has not elapsed yet"

        rows = await transport.run_write(
            cypher=(
                "MATCH (f:MemoryFact {user_id: $user_id, entry_key: $entry_key}) "
                "RETURN f.text AS text, f.expired_at AS expired_at, f.redacted_at AS redacted_at"
            ),
            params={"user_id": user_id, "entry_key": "pii-key"},
        )
        assert rows[0]["text"] == REDACTED_FACT_TEXT
        assert rows[0]["expired_at"] is not None, "a redacted fact must stop being active"
        assert rows[0]["redacted_at"] is not None

        active = await port.list_active_facts(user_id=user_id, limit=10)
        assert [fact.entry_key for fact in active] == ["plain-key"], "the survivor is the non-PII fact"

        # Idempotent: a second pass must not re-redact (that would restart the grace clock).
        again = await handler.execute(limit=50)
        assert "redacted=0" in again.detail

        # --- delete half: after grace -------------------------------------------------
        delete_after_grace = Neo4jFactRetentionHandler(port, windows=_windows(graph_pii_days=1, grace_days=0))
        deleted = await delete_after_grace.execute(limit=50)
        assert "deleted=1" in deleted.detail

        remaining = await transport.run_write(
            cypher="MATCH (f:MemoryFact {user_id: $user_id}) RETURN count(f) AS n",
            params={"user_id": user_id},
        )
        assert remaining[0]["n"] == 1, "DETACH DELETE removed the PII node and kept the rest"
    finally:
        await transport.run_write(
            cypher="MATCH (f:MemoryFact {user_id: $user_id}) DETACH DELETE f",
            params={"user_id": user_id},
        )
        await transport.aclose()


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_retention_leaves_a_fact_without_the_pii_flag_alone(
    requires_neo4j: tuple[str, str, str],
) -> None:
    """A node written before ``contains_pii`` existed reads as ``false`` — and is untouched.

    This is the deliberate direction of the unknown: treating "no flag" as PII would
    anonymize every historical fact on the first pass.
    """
    uri, user, password = requires_neo4j
    transport = Neo4jDriverTransport(uri=uri, user=user, password=password)
    port = Neo4jGraphWritePort(transport)
    user_id = f"it-retention-{uuid4().hex[:12]}"

    try:
        await transport.run_write(
            cypher=(
                "CREATE (f:MemoryFact {node_id: $node_id, user_id: $user_id, entry_key: $entry_key, "
                "text: $text, version: 1, created_at: datetime($aged)}) RETURN f.node_id AS node_id"
            ),
            params={
                "node_id": uuid4().hex[:24],
                "user_id": user_id,
                "entry_key": "legacy-key",
                "text": "Legacy fact without a PII flag.",
                "aged": (datetime.now(UTC) - timedelta(days=400)).isoformat().replace("+00:00", "Z"),
            },
        )

        handler = Neo4jFactRetentionHandler(port, windows=_windows(graph_pii_days=1, grace_days=0))
        plan = await handler.plan(limit=50)
        assert plan.candidates == 0
    finally:
        await transport.run_write(
            cypher="MATCH (f:MemoryFact {user_id: $user_id}) DETACH DELETE f",
            params={"user_id": user_id},
        )
        await transport.aclose()
