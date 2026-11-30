"""Forgotten and cleared facts lose their text in *both* graph adapters, and say so in metrics.

Why this file exists separately from ``test_repro_neo4j_fact_erasure.py``: that one pins the
Cypher contract (what is sent to Neo4j). This one pins the two halves that a Cypher assertion
cannot see:

1. the **in-memory** adapter behaves the same way — ``graph_query_backend=in_memory`` is a real
   configuration, and a fake that keeps the text after a forget makes every green test a lie;
2. both call sites report the erasure under their own closed reason (``forget``, ``clear``),
   so a mass "clear my memory" is visible on the dashboard instead of looking like no-op.
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.graph.write_port import REDACTED_FACT_TEXT, GraphFactUpsert
from palatium_ai.infrastructure.graph.in_memory_graph_write_port import InMemoryGraphWritePort

pytestmark = pytest.mark.asyncio()

_USER = "parity-user"
_KEY = "deploy-port"


async def test_the_in_memory_adapter_replaces_the_text_on_expire() -> None:
    """Parity with Neo4j: ``expired_at`` alone would leave the statement readable at ``as_of``."""
    port = InMemoryGraphWritePort()
    await port.upsert_fact(
        GraphFactUpsert(
            user_id=_USER,
            entry_key=_KEY,
            text="пароль от прод-стенда лежит в старом тикете",
            namespace="user",
        )
    )

    assert await port.expire_fact(user_id=_USER, entry_key=_KEY) is True

    # Public reads first: an expired fact must be invisible to both read paths.
    assert port.get_active_fact(user_id=_USER, entry_key=_KEY) is None
    assert port.list_facts_as_of(user_id=_USER, as_of=datetime.now(UTC)) == []
    # Then storage itself: the row survives as a structural node, but without the statement.
    # Private access is deliberate here — the public surface hides expired rows by design, so
    # it cannot answer «what does the node still store?».
    rows = list(port._by_node.values())
    assert len(rows) == 1
    assert rows[0].expired_at is not None
    assert rows[0].text == REDACTED_FACT_TEXT


async def test_a_second_expire_is_idempotent_on_the_text() -> None:
    """A repeated forget matches again («matched», not «changed») and keeps the marker.

    Idempotence is about the text: the second call must not resurrect the statement, and it
    must not reopen the expiry window (``coalesce`` in Cypher / ``or`` here).
    """
    port = InMemoryGraphWritePort()
    await port.upsert_fact(
        GraphFactUpsert(user_id=_USER, entry_key=_KEY, text="текст", namespace="user"),
    )

    assert await port.expire_fact(user_id=_USER, entry_key=_KEY) is True
    rows_after_first = list(port._by_node.values())  # see the test above
    expired_at_first = rows_after_first[0].expired_at

    assert await port.expire_fact(user_id=_USER, entry_key=_KEY) is True

    rows = list(port._by_node.values())
    assert [row.text for row in rows] == [REDACTED_FACT_TEXT]
    assert rows[0].expired_at == expired_at_first, "the expiry moment must not be rewritten"


async def test_expire_redacts_versions_that_were_already_expired() -> None:
    """The temporal Select serves a recently-expired node to earlier ``as_of`` — so its text goes too.

    This is the half a `WHERE expired_at IS NULL` filter would silently skip: a version expired
    by an earlier forget keeps its statement readable at every ``as_of`` before that moment.
    """
    port = InMemoryGraphWritePort()
    await port.upsert_fact(
        GraphFactUpsert(user_id=_USER, entry_key=_KEY, text="старая версия", namespace="user"),
    )
    assert await port.expire_fact(user_id=_USER, entry_key=_KEY) is True
    first = next(iter(port._by_node.values()))
    # Simulate a legacy row: expired with the statement still in the text (pre-§2.1 data).
    first.text = "старая версия"

    assert await port.expire_fact(user_id=_USER, entry_key=_KEY) is True

    assert first.text == REDACTED_FACT_TEXT


@dataclass
class _RecordingGraph:
    """Minimal ``GraphWritePort`` for the clear path: one page of facts, then nothing."""

    facts: list[Any]
    expired: list[str]

    async def list_active_facts(self, *, user_id: str, limit: int) -> list[Any]:
        page, self.facts = self.facts[:limit], self.facts[limit:]
        return page

    async def expire_fact(self, *, user_id: str, entry_key: str) -> bool:
        self.expired.append(entry_key)
        return True


async def test_clear_graph_reports_every_redacted_fact_under_the_clear_reason() -> None:
    """``clear`` is a closed reason; counting only retention would hide a full memory wipe."""
    from palatium_ai.application.services.memory_op_worker import MemoryOpWorker

    graph = _RecordingGraph(
        facts=[type("Fact", (), {"entry_key": "a"})(), type("Fact", (), {"entry_key": "b"})()],
        expired=[],
    )
    worker = MemoryOpWorker.__new__(MemoryOpWorker)  # only the graph is needed by this handler
    worker._graph = graph  # the handler under test reads exactly this field

    before = agent_metrics.memory_graph_redacted_count("clear")
    await worker._handle_clear_graph(  # the handler under test
        type("Record", (), {"user_id": _USER, "reason": "user_clear"})()
    )

    assert graph.expired == ["a", "b"]
    assert agent_metrics.memory_graph_redacted_count("clear") == before + 2


class _ForgetPort:
    async def forget(self, *, namespace: str, key: str) -> bool:
        return True


class _ExpiringGraph:
    def __init__(self, *, ok: bool) -> None:
        self._ok = ok

    async def expire_fact(self, *, user_id: str, entry_key: str) -> bool:
        return self._ok


def _forget_arguments() -> dict[str, object]:
    return {"user_id": _USER, "namespace_kind": "user", "scope_id": _USER, "entry_key": _KEY}


async def test_forget_memory_reports_the_redaction_under_the_forget_reason() -> None:
    """``forget`` is a closed reason; a graph text erased without a counter is invisible."""
    from palatium_ai.infrastructure.mcp.memory_tool_ops import forget_memory

    before = agent_metrics.memory_graph_redacted_count("forget")
    result = await forget_memory(
        cast("Any", _ForgetPort()),
        _forget_arguments(),
        graph_write=cast("Any", _ExpiringGraph(ok=True)),
    )

    payload = json.loads(result.content[0]["text"])
    assert payload["graph_expired"] is True
    assert agent_metrics.memory_graph_redacted_count("forget") == before + 1


async def test_forget_memory_counts_nothing_when_the_graph_erase_did_not_happen() -> None:
    """Negative control: a counter incremented unconditionally would make the metric fiction.

    Best-effort graph expiry is deliberate (060): the medium-forget result is returned anyway,
    but then there is no erased text to count, and the payload says ``graph_expired: false``.
    """
    from palatium_ai.infrastructure.mcp.memory_tool_ops import forget_memory

    before = agent_metrics.memory_graph_redacted_count("forget")
    result = await forget_memory(
        cast("Any", _ForgetPort()),
        _forget_arguments(),
        graph_write=cast("Any", _ExpiringGraph(ok=False)),
    )

    payload = json.loads(result.content[0]["text"])
    assert payload["graph_expired"] is False
    assert agent_metrics.memory_graph_redacted_count("forget") == before
