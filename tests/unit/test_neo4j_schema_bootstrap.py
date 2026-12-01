"""Unit tests for Neo4j MemoryFact runtime schema bootstrap (Phase 4)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from palatium_ai.infrastructure.memory.neo4j_schema import (
    _CONSTRAINT_STATEMENTS,
    _INDEX_STATEMENTS,
    ensure_memory_schema,
)

# The bootstrap runs: two backfills (expired_at, trust), then one query per index, then one
# per constraint. Derived rather than hard-coded so adding an index does not require editing
# three counters (the *content* of the statements is asserted below, which is the contract).
_SCHEMA_CALLS = len(_INDEX_STATEMENTS) + len(_CONSTRAINT_STATEMENTS)
_BACKFILLS = 2


def _ok() -> MagicMock:
    return MagicMock(records=[])


@pytest.mark.asyncio()
async def test_ensure_memory_schema_idempotent() -> None:
    driver = AsyncMock()
    # First backfill: full batch then drained; second backfill: drained; then schema calls.
    driver.execute_query.side_effect = [
        MagicMock(records=[{"n": 5000}]),
        MagicMock(records=[{"n": 0}]),
        MagicMock(records=[{"n": 0}]),
        *[_ok() for _ in range(_SCHEMA_CALLS)],
    ]

    result = await ensure_memory_schema(driver)

    assert result == 5000
    assert driver.execute_query.call_count == 3 + _SCHEMA_CALLS
    statements = [str(call.args[0]) for call in driver.execute_query.call_args_list]
    assert any("CREATE CONSTRAINT memory_fact_node_id" in statement for statement in statements)
    assert any("REQUIRE f.node_id IS UNIQUE" in statement for statement in statements)
    # Retention selects PII facts by creation age; without this index every pass scans the graph.
    assert any("memory_fact_pii_created" in statement for statement in statements)


@pytest.mark.asyncio()
async def test_a_legacy_fact_gets_the_documented_trust_instead_of_a_missing_key() -> None:
    """``UnknownPropertyKeyWarning: trust`` came from nodes written before the property.

    The fix is data, not a query change: stamp the documented default (the same
    ``inferred`` ``GraphFactPolicy.resolve_trust`` returns) and register the key with an
    index, so Neo4j no longer plans a read of an unknown property.
    """
    driver = AsyncMock()
    driver.execute_query.side_effect = [
        MagicMock(records=[{"n": 0}]),
        MagicMock(records=[{"n": 3}]),
        MagicMock(records=[{"n": 0}]),
        *[_ok() for _ in range(_SCHEMA_CALLS)],
    ]

    await ensure_memory_schema(driver)

    statements = [str(call.args[0]) for call in driver.execute_query.call_args_list]
    trust_backfill = next(statement for statement in statements if "f.trust IS NULL" in statement)
    assert "SET f.trust = $trust" in trust_backfill
    assert any("memory_fact_trust" in statement for statement in statements)
    trust_params = next(call.args[1] for call in driver.execute_query.call_args_list if "f.trust IS NULL" in str(call.args[0]))
    assert trust_params["trust"] == "inferred", "a legacy node must not be promoted by the backfill"


@pytest.mark.asyncio()
async def test_ensure_memory_schema_single_partial_batch() -> None:
    driver = AsyncMock()
    driver.execute_query.side_effect = [
        MagicMock(records=[{"n": 42}]),
        *[_ok() for _ in range(_BACKFILLS - 1 + _SCHEMA_CALLS)],
    ]

    result = await ensure_memory_schema(driver)

    assert result == 42
    assert driver.execute_query.call_count == 1 + (_BACKFILLS - 1) + _SCHEMA_CALLS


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
    assert driver.execute_query.call_count == _BACKFILLS + _SCHEMA_CALLS
