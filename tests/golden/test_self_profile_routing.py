"""Golden cutover: `get_current_user` is chosen by domain, not by one wording (step 1.11).

Baseline (docs/AGENT_P8_DIAGNOSIS.md §3.1, §7): of four reference variants only
«кто я в СЭД?» reached the tool; «мои роли», «мой отдел», «дай мои контакты» fell through
to `search_documents` or to the identity path. The unit suite pins the predicate; this
file pins the seam that actually runs in a turn — Continuity names ``edms_corpus`` and
the planner must bind the employee's own card without the model's help.

No LLM here: the graph cares which tool the plan asks for, not how it is phrased.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from tests.conftest import FakeMCPRegistry


def _planner_input(user_text: str) -> ContextWeaverInput:
    return ContextWeaverInput(
        task_id="golden-self-profile",
        user_text=user_text,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="self-profile",
        requires_mcp=True,
        has_attachment_context=False,
        file_reference="none",  # type: ignore[arg-type]
        answer_source="edms_corpus",
    )


async def _planned_tool(user_text: str) -> tuple[str, str]:
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bundle = await ExecutionPlanner(capability_index=index).build(_planner_input(user_text))
    step = bundle.steps[0]
    return step.server_name, step.tool_name


@pytest.mark.asyncio()
@pytest.mark.parametrize(
    "ask",
    (
        # Reference variants that used to miss the tool.
        "мои роли",
        "мой отдел",
        "дай мои контакты",
        # Colloquial and typo forms of the same question.
        "какие у меня роли в системе",
        "в каком я отделе",
        "дай мои кантакты",
    ),
)
async def test_self_profile_ask_binds_the_employee_card(ask: str) -> None:
    assert await _planned_tool(ask) == ("edms", "get_current_user")


@pytest.mark.asyncio()
@pytest.mark.parametrize(
    "ask,tool",
    (
        # Documents of my department is a search over an organisational slice.
        ("покажи документы моего отдела", "search_documents"),
        # Who works in my department is the roster of other people.
        ("кто работает в моём отделе", "list_department_employees"),
    ),
)
async def test_search_asks_keep_their_own_tool(ask: str, tool: str) -> None:
    assert await _planned_tool(ask) == ("edms", tool)
