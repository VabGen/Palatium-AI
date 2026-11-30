# tests/unit/test_repro_neo4j_fact_erasure.py

"""Contract (2026-11-27): Neo4j no longer keeps the fact text after "forget".

1. ``Neo4jGraphWritePort.expire_fact`` now replaces ``f.text`` with
   :data:`REDACTED_FACT_TEXT` and sets ``redacted_at`` alongside ``expired_at``; the
   in-memory adapter mirrors it. ``clear_user_graph`` walks the user's facts and calls the
   same method, so an approved forget **and** an approved clear neutralise the statement in
   every superseded/expired node — including the ``as_of`` read path. **Closed** (design
   §2.1); the former red repro is the green contract below.
2. The retention policy already routes ``neo4j_memory_fact`` to ``anonymize``
   (``domain/policies/retention.py``) and lists it in ``ALL_RETENTION_CLASSES``, but
   ``jobs/retention.py:_handlers_for`` registered no handler, so the class was a policy
   snapshot with no executor. **Closed**: the class now has an executor
   (``Neo4jFactRetentionHandler`` + ``GraphFactRetentionPort``), so the registration
   assertion is a green gate rather than an ``xfail``.

The assertions encode the contract, not the implementation: the expire statement must
neutralise ``f.text`` (set/remove it), and the handler registry must contain the class.
The graph transport is a fake — no Neo4j connection is opened.
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from palatium_ai.application.services.retention.windows import retention_windows_from_settings
from palatium_ai.core.config.settings import Settings
from palatium_ai.domain.graph.write_port import REDACTED_FACT_TEXT
from palatium_ai.infrastructure.graph.neo4j_graph_write_port import Neo4jGraphWritePort
from palatium_ai.jobs.retention import _handlers_for

# Every test in this file is async (strict mode), so the module-level mark is exact — no
# sync test can be mis-marked here.
pytestmark = pytest.mark.asyncio()


class _RecordingTransport:
    """Minimal GraphWritePort transport: records Cypher, answers the count query."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def run_write(self, *, cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        self.calls.append((cypher, dict(params)))
        return [{"n": 1}]

    async def aclose(self) -> None:
        return None


async def test_forget_neutralises_the_fact_text_in_the_graph() -> None:
    """The expire statement replaces the text; ``expired_at`` alone would keep it readable."""
    transport = _RecordingTransport()
    port = Neo4jGraphWritePort(transport)

    assert await port.expire_fact(user_id="repro-user", entry_key="deploy-port") is True

    cypher, params = transport.calls[0]
    assert "f.text" in cypher or "REMOVE f.text" in cypher
    assert params["user_id"] == "repro-user"
    assert params["entry_key"] == "deploy-port"


async def test_expire_fact_is_owner_scoped_and_parameterised() -> None:
    """Control: the WHERE clause and the parameterisation are not what changed.

    The parameter set is asserted **exactly**: adding the marker is a deliberate contract
    change (a constant, not user text), and any future parameter that appears here must be
    justified in this test rather than slip in.
    """
    transport = _RecordingTransport()
    port = Neo4jGraphWritePort(transport)

    assert await port.expire_fact(user_id="repro-user", entry_key="deploy-port") is True

    cypher, params = transport.calls[0]
    assert "user_id: $user_id" in cypher
    assert "entry_key: $entry_key" in cypher
    assert "repro-user" not in cypher
    assert params == {
        "user_id": "repro-user",
        "entry_key": "deploy-port",
        "redacted_text": REDACTED_FACT_TEXT,
    }
    assert REDACTED_FACT_TEXT == "[redacted]"


async def test_retention_registers_a_handler_for_neo4j_memory_fact() -> None:
    settings = Settings()
    handlers = _handlers_for(
        cast("Any", object()),
        retention_windows_from_settings(settings),
        blob_store=cast("Any", object()),
        settings=settings,
    )
    assert "neo4j_memory_fact" in handlers
    # Registered even without a graph — and it says so instead of reporting a zero.
    assert handlers["neo4j_memory_fact"].retention_class == "neo4j_memory_fact"
