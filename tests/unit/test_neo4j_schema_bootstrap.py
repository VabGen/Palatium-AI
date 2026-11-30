"""Unit tests for Neo4j MemoryFact runtime schema bootstrap (Phase 4)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from palatium_ai.infrastructure.memory.neo4j_schema import (
    _CONSTRAINT_STATEMENTS,
    _INDEX_STATEMENTS,
    ensure_memory_schema,
)

# The bootstrap runs: backfill batches, then one query per index, then one per constraint.
# Derived rather than hard-coded so adding an index does not require editing three counters
# (the *content* of the statements is asserted below, which is the real contract).
_SCHEMA_CALLS = len(_INDEX_STATEMENTS) + len(_CONSTRAINT_STATEMENTS)


def _ok() -> MagicMock:
    return MagicMock(records=[])


@pytest.mark.asyncio()
async def test_ensure_memory_schema_idempotent() -> None:
    driver = AsyncMock()
    # First call: full batch; second: drained; then one query per schema statement.
    driver.execute_query.side_effect = [
        MagicMock(records=[{"n": 5000}]),
        MagicMock(records=[{"n": 0}]),
        *[_ok() for _ in range(_SCHEMA_CALLS)],
    ]

    result = await ensure_memory_schema(driver)

    assert result == 5000
    assert driver.execute_query.call_count == 2 + _SCHEMA_CALLS
    statements = [str(call.args[0]) for call in driver.execute_query.call_args_list]
    assert any("CREATE CONSTRAINT memory_fact_node_id" in statement for statement in statements)
    assert any("REQUIRE f.node_id IS UNIQUE" in statement for statement in statements)
    # Retention selects PII facts by creation age; without this index every pass scans the graph.
    assert any("memory_fact_pii_created" in statement for statement in statements)


@pytest.mark.asyncio()
async def test_ensure_memory_schema_single_partial_batch() -> None:
    driver = AsyncMock()
    driver.execute_query.side_effect = [
        MagicMock(records=[{"n": 42}]),
        *[_ok() for _ in range(_SCHEMA_CALLS)],
    ]

    result = await ensure_memory_schema(driver)

    assert result == 42
    assert driver.execute_query.call_count == 1 + _SCHEMA_CALLS


@pytest.mark.asyncio()
async def test_constraint_failure_is_reported_but_does_not_abort_startup() -> None:
    """Legacy duplicates block the constraint; startup must still come up, loudly."""
    driver = AsyncMock()

    async def _execute(statement: str, **_kwargs: object) -> MagicMock:
        if "CREATE CONSTRAINT" in statement:
            raise RuntimeError("ConstraintCreationFailed: duplicate node_id")
        return MagicMock(records=[])

    driver.execute_query.side_effect = _execute

    result = await ensure_memory_schema(driver)

    assert result == 0
    assert driver.execute_query.call_count == 1 + _SCHEMA_CALLS
