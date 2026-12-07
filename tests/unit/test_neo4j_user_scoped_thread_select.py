# tests/unit/test_neo4j_user_scoped_thread_select.py

"""L4 Select with a live thread also returns user-scoped (empty thread_id) facts."""

from __future__ import annotations

import pytest

from palatium_ai.infrastructure.graph.neo4j_graph_write_port import Neo4jGraphWritePort


class _FakeWriteTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def run_write(self, *, cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        self.calls.append((cypher, params))
        if "f.thread_id = $thread_id" in cypher:
            return [
                {
                    "node_id": "thread-node",
                    "user_id": "u1",
                    "entry_key": "thread-fact",
                    "text": "thread scoped",
                    "kind": "fact",
                    "importance": 0.4,
                    "confidence": 0.5,
                    "version": 1,
                    "source_type": "promote",
                    "contains_pii": False,
                    "trust": "inferred",
                }
            ]
        if "f.thread_id = ''" in cypher:
            return [
                {
                    "node_id": "user-node",
                    "user_id": "u1",
                    "entry_key": "profile:user.preferred_name",
                    "text": "user.preferred_name: Гена",
                    "kind": "preference",
                    "importance": 0.9,
                    "confidence": 1.0,
                    "version": 1,
                    "source_type": "promote",
                    "contains_pii": False,
                    "trust": "verified",
                }
            ]
        return []

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio()
async def test_list_active_facts_with_thread_includes_user_scoped_empty_thread() -> None:
    transport = _FakeWriteTransport()
    port = Neo4jGraphWritePort(transport)

    facts = await port.list_active_facts(user_id="u1", limit=8, thread_id="chat-1")

    assert len(transport.calls) == 2
    thread_cypher, thread_params = transport.calls[0]
    user_cypher, user_params = transport.calls[1]
    assert "f.thread_id = $thread_id" in thread_cypher
    assert "f.thread_id IS NULL OR f.thread_id" not in thread_cypher
    assert thread_params["thread_id"] == "chat-1"
    assert "f.thread_id = ''" in user_cypher
    assert "thread_id" not in user_params
    keys = {fact.entry_key for fact in facts}
    assert keys == {"thread-fact", "profile:user.preferred_name"}
    # Higher importance user-scoped fact ranks first.
    assert facts[0].entry_key == "profile:user.preferred_name"
