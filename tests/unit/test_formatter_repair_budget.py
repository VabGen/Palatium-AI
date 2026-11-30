"""F7: the repair budget escalates from the attempt that just failed (C21, C22).

``repair_max_tokens`` was always called with the *first* attempt's ceiling, so two
length stops in a row asked for the same doubled number twice — the second draft could
only truncate again, and ``FORMATTER_SCHEMA_REPAIR_ATTEMPTS = 3`` was partly wasted.

Mutation check (docstring-level): before the fix the first test below fails because
``repair_max_tokens(previous, truncated=True)`` was computed from the profile ceiling,
not from the budget the failed repair actually had.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.agents.formatter.budgets import repair_max_tokens
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.formatter.repair import generate_document
from palatium_ai.application.orchestration.policy import repair_completion_ceiling
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan


def _task() -> FormatterInput:
    return FormatterInput(
        task_id="t-repair-budget",
        context_packet=ContextPacket(
            task_id="t-repair-budget",
            user_text="hi",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
        ),
        worker_summary="Done.",
        response_locale="en-US",
    )


def _truncated(content: str) -> LLMCompletion:
    return LLMCompletion(content=content, model="test", finish_reason="length")


def test_a_second_truncation_escalates_from_the_first_repair_budget() -> None:
    """C21: the second repair must ask for more than the number that already truncated."""
    first = repair_max_tokens(1_024, truncated=True)
    second = repair_max_tokens(first, truncated=True)

    assert second > first


def test_a_schema_error_keeps_the_budget_it_had() -> None:
    """C22: ``repair_ceiling_tokens`` caps a *length-stop* repair, not a schema error.

    ``policy.yaml`` documents the ceiling as "the cap for the one repair attempt after a
    length stop". A schema error is not a size problem, so shrinking the budget below the
    profile ceiling would only pay for the same defect twice.
    """
    above = repair_completion_ceiling() + 1

    assert repair_max_tokens(above, truncated=False) == above


@pytest.mark.asyncio()
async def test_generate_document_escalates_each_repair(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop must pass the failed attempt's budget back, not the original ceiling."""
    monkeypatch.setattr(
        "palatium_ai.application.agents.formatter.repair.markdown_to_content_document",
        lambda _markdown, _task: (_ for _ in ()).throw(ValueError("boom")),
    )
    harness = AsyncMock()
    harness.call_llm = AsyncMock(side_effect=[_truncated("a"), _truncated("b"), _truncated("c")])

    with pytest.raises(ValueError, match="boom"):
        await generate_document(
            harness=harness,
            config=FORMATTER_CONFIG,
            messages=[ChatMessage(role="user", content="hi")],
            task_input=_task(),
            max_tokens=1_024,
            agent_role=FORMATTER_CONFIG.role,
        )

    budgets = [call.kwargs["max_tokens"] for call in harness.call_llm.await_args_list]
    assert budgets == [1_024, 2_048, 4_096]
