# tests/contract/test_profile_statement_wiring.py

"""The stated-fact write is wired into the turn, not only defined (SPEC-005 §11 п.1, D4).

A domain predicate nobody calls is a stub. This test drives the real pre-graph step
(``IntentGraphRunner._prepare_graph_input``) — the same seam the dialog/session/attachment
reads happen on — and asserts what the store holds afterwards:

* «меня зовут Геннадий» lands under the one canonical key with the literal value and
  ``trust=verified`` (the user typed it; no card is needed for a direct statement);
* the isolation switch (``use_memory=False``) writes nothing;
* a turn with no stated fact writes nothing — the write is a consequence of the statement,
  not of "every turn writes a profile row".
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_graph_runner import IntentGraphRunner
from palatium_ai.application.services.memory_recall import load_profile
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key
from palatium_ai.domain.memory.types import MEMORY_ORIGIN_KEY, MEMORY_TRUST_KEY
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

pytestmark = pytest.mark.asyncio()

_USER = "user-stated-fact"
_THREAD = "thread-stated-fact"
_NAME_KEY = profile_entry_key("user.preferred_name")


class _Session:
    context: dict[str, object] = {}


class _Sessions:
    """Minimal session service: the runner reads a row and that is all this step needs."""

    async def get_session(self, *, thread_id: str) -> _Session:
        return _Session()

    async def touch_session(self, **kwargs: object) -> None:
        return None


async def _prepare(port: InMemoryMemoryPort, text: str, *, use_memory: bool = True) -> None:
    runner = IntentGraphRunner(
        cast("Any", None),
        session_service=_Sessions(),  # type: ignore[arg-type]
        cost_budget=CostBudgetService(),
        memory_port=port,
    )
    await runner._prepare_graph_input(
        text=text,
        thread_id=_THREAD,
        task_id="task-stated-fact",
        user_id=_USER,
        org_id=None,
        revision_feedback=None,
        untrusted_context="",
        attachment_context=None,
        use_memory=use_memory,
    )


async def test_a_stated_name_lands_under_the_canonical_key() -> None:
    port = InMemoryMemoryPort()

    await _prepare(port, "Привет, меня зовут Геннадий")

    stored = await port.get(namespace=user_namespace(_USER), key=_NAME_KEY)
    assert stored is not None, "the stated name must be stored under profile:<slot>"
    assert stored["value"] == "Геннадий", "the value is the user's literal word, not a guess"
    assert str(stored[MEMORY_ORIGIN_KEY]) == "system"
    assert str(stored[MEMORY_TRUST_KEY]) == "verified"


async def test_the_stored_name_is_readable_on_the_next_turn() -> None:
    port = InMemoryMemoryPort()
    await _prepare(port, "меня зовут Геннадий")

    projection = await load_profile(port, user_id=_USER)

    assert projection.usable_name == "Геннадий"


async def test_the_isolation_switch_writes_nothing() -> None:
    port = InMemoryMemoryPort()

    await _prepare(port, "меня зовут Геннадий", use_memory=False)

    assert await port.get(namespace=user_namespace(_USER), key=_NAME_KEY) is None


async def test_a_turn_without_a_stated_fact_writes_no_profile_row() -> None:
    port = InMemoryMemoryPort()

    await _prepare(port, "сделай сводку по файлу")

    projection = await load_profile(port, user_id=_USER)
    assert projection.facts == ()
