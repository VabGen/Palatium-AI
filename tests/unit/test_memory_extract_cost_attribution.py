"""Extract job binds user_id/org_id before memory_keeper Harness LLM calls."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from palatium_ai.application.services.memory_extract import MemoryExtractJob, MemoryExtractService
from palatium_ai.core.logging.context import org_id_var, user_id_var
from palatium_ai.domain.agents.memory_keeper import MemoryKeeperOutput
from palatium_ai.domain.agents.messages import AgentOutput


@pytest.mark.asyncio()
async def test_process_job_binds_job_owner_for_cost_tracker() -> None:
    seen: dict[str, str | None] = {}

    async def _execute(_agent: object, _input: object) -> AgentOutput:
        seen["user_id"] = user_id_var.get()
        seen["org_id"] = org_id_var.get()
        return AgentOutput(
            task_id=uuid4(),
            status="success",
            confidence=1.0,
            output=MemoryKeeperOutput(facts=(), reasoning="none"),
        )

    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(side_effect=_execute)
    memory_keeper = MagicMock()
    memory_keeper.config = SimpleNamespace(role="memory_keeper")
    memory_port = MagicMock()
    memory_port.search = AsyncMock(return_value=[])
    dialog = MagicMock()
    dialog.list_turns = AsyncMock(return_value=[])
    service = MemoryExtractService(
        harness=harness,  # type: ignore[arg-type]
        memory_keeper=memory_keeper,  # type: ignore[arg-type]
        memory_port=memory_port,  # type: ignore[arg-type]
        memory_persistence=MagicMock(),  # type: ignore[arg-type]
        job_queue=MagicMock(),  # type: ignore[arg-type]
        dialog_turn_store=dialog,  # type: ignore[arg-type]
    )
    # Force a non-empty excerpt so the keeper runs.
    service._load_excerpt = AsyncMock(return_value="user: my name is Ada")  # type: ignore[method-assign]

    job = MemoryExtractJob(
        task_id=str(uuid4()),
        thread_id="thread-1",
        user_id="user-extract",
        org_id="org-extract",
    )
    await service._process_job(job)

    assert seen["user_id"] == "user-extract"
    assert seen["org_id"] == "org-extract"
