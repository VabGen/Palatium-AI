"""REPRO P1-1 (updated to option (a)) — Clear Memories scope, end to end.

History: this file was written **red** against ``clear_namespace(user_id=<human>)``,
which erased only rows the human owns directly and left the thread namespace (and the
scratchpad inside it) intact. The fix names the human's threads from the ``sessions``
table and clears each thread namespace under its own owner (``thread:<id>``); it needs
no schema change (option (a)). Option (b) — a dedicated owner column — is the recorded
next step in ``docs/hardening/MASTER_PLAN.md``.

Product decision this file pins (owner's answer, 2026-11-27):

* personal tiers (``user/`` + own ``chat/thread/`` + scratchpad) — deleted;
* shared ``org/`` — **not** deleted by a personal clear (it is not "my memory");
* a ``thread:`` bucket without a ``sessions`` row — not guessed at; retention (by
  ``expires_at``, platform-wide) owns it.

Run (named explicitly on purpose — a bare ``pytest tests/`` does not collect this
file, so a repro cannot break the gate by accident):

    uv run pytest tests/repro/repro_clear_memory_scope.py -q

The gated copy of these assertions lives in ``tests/unit/test_memory_clear_scope.py``;
this file keeps the narrative and the original in-memory seed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.services.memory_clear_service import MemoryClearService
from palatium_ai.application.services.session_scratchpad import (
    SCRATCHPAD_ENTRY_KEY,
    SessionScratchpadService,
)
from palatium_ai.domain.hitl.cards import HITLCardView, default_tool_approval_options
from palatium_ai.domain.memory.namespaces import (
    org_namespace,
    thread_namespace,
    user_namespace,
)
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

USER_ID = "user-1"
THREAD_ID = "thread-1"
ORG_ID = "org-1"

PAD_SLOT = ScratchpadSlot(key="pin-port", text="порт 5433", kind="fact", confidence=1.0)


async def _seed(port: InMemoryMemoryPort) -> None:
    """One row in every tier a human's "clear" is expected to touch."""
    await port.put(
        namespace=user_namespace(USER_ID),
        key="pref-lang",
        value={"text": "предпочитает русский", "kind": "preference", "confidence": 1.0},
    )
    await port.put(
        namespace=thread_namespace(THREAD_ID),
        key="pin-port",
        value={"text": "порт 5433", "kind": "fact", "confidence": 1.0},
    )
    await port.put(
        namespace=org_namespace(ORG_ID),
        key="org-note",
        value={"text": "регламент", "kind": "fact", "confidence": 1.0},
    )
    await SessionScratchpadService(port).save(
        SessionScratchpad(thread_id=THREAD_ID, slots=(PAD_SLOT,)),
        user_id=USER_ID,
    )


def _card(*, task_id: str) -> HITLCardView:
    return HITLCardView(
        card_id="hitl-clear",
        thread_id=THREAD_ID,
        task_id=task_id,
        purpose="mcp_tool_approval",
        title="Approve MCP tool: platform.clear_memory",
        body="clear",
        options=default_tool_approval_options(),
        risk_score=0.9,
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
        owner_user_id=USER_ID,
        org_id=ORG_ID,
    )


@pytest.mark.asyncio()
async def test_clear_service_erases_personal_tiers_and_keeps_org() -> None:
    """Product path (HITL card → execute): personal rows gone, shared org rows stay."""
    port = InMemoryMemoryPort()
    await _seed(port)

    hitl = SimpleNamespace(create_tool_approval_card=AsyncMock(side_effect=lambda **kwargs: _card(task_id=kwargs["task_id"])))
    ops = SimpleNamespace(enqueue=AsyncMock(return_value="enqueued"))
    sessions = SimpleNamespace(list_thread_ids=AsyncMock(return_value=[THREAD_ID]))
    service = MemoryClearService(
        hitl_service=hitl,
        memory_port=port,
        memory_op_queue=ops,
        session_service=sessions,
    )

    card = await service.request_clear(thread_id=THREAD_ID, owner_user_id=USER_ID, org_id=ORG_ID)
    await service.execute_after_approval(task_id=card.task_id)

    assert await port.get(namespace=user_namespace(USER_ID), key="pref-lang") is None
    assert await port.get(namespace=thread_namespace(THREAD_ID), key="pin-port") is None
    assert await port.get(namespace=thread_namespace(THREAD_ID), key=SCRATCHPAD_ENTRY_KEY) is None
    # The correction to the original repro: org rows are shared, not personal.
    assert await port.get(namespace=org_namespace(ORG_ID), key="org-note") is not None
