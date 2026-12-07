"""Living assistant: answer_source steers MCP discovery (post-W5 seam)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from tests.conftest import FakeMCPRegistry


@pytest.fixture(autouse=True)
def _enable_file_reread(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.core.config import get_settings

    monkeypatch.setenv("ATTACHMENTS_FILE_REREAD_PCT", "100")
    get_settings.cache_clear()


def _input(**overrides: object) -> ContextWeaverInput:
    payload: dict[str, object] = {
        "task_id": "disc",
        "user_text": "ищи в СЭД контрагента",
        "task_kind": "knowledge_request",
        "route": "researcher",
        "route_plan": "disc",
        "requires_mcp": True,
        "has_attachment_context": False,
        "file_reference": "none",
        "answer_source": "edms_corpus",
    }
    payload.update(overrides)
    return ContextWeaverInput(**payload)  # type: ignore[arg-type]


@pytest.mark.asyncio()
async def test_edms_corpus_binds_search_documents_without_english_overlap() -> None:
    """RU СЭД cue has weak English descriptor overlap — Continuity world still binds EDMS."""
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best(
        "ищи в СЭД",
        (),
        answer_source="edms_corpus",
    )
    assert bound is not None
    assert bound.server_name == "edms"
    assert bound.tool_name == "search_documents"


@pytest.mark.asyncio()
async def test_knowledge_corpus_does_not_force_edms() -> None:
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bound = await index.resolve_best(
        "ищи в СЭД",
        (),
        answer_source="knowledge_corpus",
    )
    # Without EDMS in the pool and without English overlap → no invent.
    assert bound is None or bound.server_name != "edms"


@pytest.mark.asyncio()
async def test_planner_edms_corpus_binds_edms_not_reread() -> None:
    index = MCPCapabilityIndex(FakeMCPRegistry())
    bundle = await ExecutionPlanner(capability_index=index).build(
        _input(file_reference="thread_file", answer_source="edms_corpus")
    )
    step = bundle.steps[0]
    # «контрагента» is an explicit SED directory/catalog cue (``DIRECTORY_LOOKUP_TERMS``),
    # so the structural preference binds ``search_directory`` — still EDMS, never a local
    # re-read. The default ``search_documents`` binding is covered by
    # ``test_edms_corpus_binds_search_documents_without_english_overlap`` above.
    assert (step.server_name, step.tool_name) == ("edms", "search_directory")
    assert step.requires_tool_call is True


@pytest.mark.asyncio()
async def test_planner_edms_without_index_does_not_search_knowledge() -> None:
    """Fail-closed on missing EDMS binding — never platform.search_knowledge for edms world."""
    bundle = await ExecutionPlanner(capability_index=None).build(_input())
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) != ("platform", "search_knowledge")
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")
