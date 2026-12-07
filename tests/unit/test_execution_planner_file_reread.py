"""ExecutionPlanner — a thread file re-read binds platform.read_attachment (055, 070)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput


@pytest.fixture(autouse=True)
def _enable_file_reread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Full rollout for the structural tests; the gate itself is covered below."""
    from palatium_ai.core.config import get_settings

    monkeypatch.setenv("ATTACHMENTS_FILE_REREAD_PCT", "100")
    get_settings.cache_clear()


def _input(**overrides: object) -> ContextWeaverInput:
    payload: dict[str, object] = {
        "task_id": "t1",
        "user_text": "а из БД взять этот файл и ещё раз прочитать",
        "task_kind": "knowledge_request",
        "route": "researcher",
        "route_plan": "re-read the upload from storage",
        "requires_mcp": True,
        "has_attachment_context": False,
        "file_reference": "thread_file",
    }
    payload.update(overrides)
    return ContextWeaverInput(**payload)  # type: ignore[arg-type]  # test builder (017)


@pytest.mark.asyncio()
async def test_thread_file_binds_read_then_reason_by_default() -> None:
    """Analysis / summary / recommendations re-read: synthesize, do not dump the file."""
    bundle = await ExecutionPlanner(capability_index=None).build(_input())

    step = bundle.steps[0]
    assert step.strategy == "retrieve_then_reason"
    assert step.requires_tool_call is True
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
    assert bundle.requires_tool_call is True
    assert "Synthesize" in (step.rationale or "")


@pytest.mark.asyncio()
async def test_edms_corpus_cue_skips_forced_reread_without_discovery() -> None:
    """answer_source=edms_corpus must not force platform.read_attachment (ADR 0032 W3)."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(
            user_text="ищи в СЭД",
            file_reference="thread_file",
            answer_source="edms_corpus",
            requires_mcp=True,
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")


@pytest.mark.asyncio()
async def test_verbatim_thread_file_seals_direct_tool_call() -> None:
    """Intent ``verbatim_extraction`` keeps the OCR body as the answer (W10.2)."""
    from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

    bundle = await ExecutionPlanner(capability_index=None).build(_input(candidate_capabilities=(VERBATIM_EXTRACTION_CAPABILITY,)))

    step = bundle.steps[0]
    assert step.strategy == "direct_tool_call"
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
    assert "verbatim_extraction" in (step.rationale or "")


@pytest.mark.asyncio()
async def test_analysis_shape_blocks_seal_even_with_verbatim_tag() -> None:
    """Defense-in-depth: mistagged capability must not dump the file under analysis."""
    from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(
            candidate_capabilities=(VERBATIM_EXTRACTION_CAPABILITY,),
            response_shape="document_analysis",
        )
    )

    step = bundle.steps[0]
    assert step.strategy == "retrieve_then_reason"
    assert step.tool_name == "read_attachment"


@pytest.mark.asyncio()
async def test_sticky_fence_does_not_suppress_thread_file_reread() -> None:
    """SB2 sticky can set has_attachment_context without a fresh upload (W10.2 att_partial).

    Continuity's ``thread_file`` axis is SoT for storage re-read; sticky must not
    divert the planner onto reason_only (055 — class fix, not phrase gate).
    """
    bundle = await ExecutionPlanner(capability_index=None).build(_input(has_attachment_context=True))

    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
    assert step.strategy == "retrieve_then_reason"
    assert step.requires_tool_call is True


@pytest.mark.asyncio()
async def test_parallel_research_half_honors_thread_file_reread() -> None:
    """P0: parallel half must not fence→reason_only when Continuity bound thread_file."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(
            has_attachment_context=True,
            file_reference="thread_file",
            attachment_scope="all",
            answer_source="thread_attachments",
            candidate_capabilities=("retrieve", "analytics"),
        )
    )
    assert len(bundle.steps) >= 2
    research = bundle.steps[0]
    assert (research.server_name, research.tool_name) == ("platform", "read_attachment")
    assert "every file" in (research.rationale or "")


@pytest.mark.asyncio()
async def test_axis_none_keeps_the_retrieval_path() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(file_reference="none", requires_mcp=False),
    )

    step = bundle.steps[0]
    assert step.strategy == "retrieve_then_reason"
    assert step.tool_name == "search_knowledge"


@pytest.mark.asyncio()
async def test_attachments_world_plans_reread_without_thread_file_axis() -> None:
    """P1: answer_source=thread_attachments owns storage tools even if file_reference unset."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(
            file_reference="none",
            answer_source="thread_attachments",
            requires_mcp=False,
        ),
    )

    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
    assert step.requires_tool_call is True


@pytest.mark.asyncio()
async def test_non_researcher_route_does_not_re_read() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(_input(route="formatter"))

    step = bundle.steps[0]
    assert step.strategy == "format_only"
    assert step.tool_name is None


@pytest.mark.asyncio()
async def test_re_read_plan_carries_an_explainable_rationale() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(_input())

    rationale = bundle.steps[0].rationale or ""
    assert rationale
    assert "thread file" in rationale.lower()


@pytest.mark.asyncio()
async def test_rollout_off_keeps_the_pre_existing_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """PCT=0 is the one-variable rollback: the turn must not dispatch the read (055)."""
    from palatium_ai.core.config import get_settings

    monkeypatch.setenv("ATTACHMENTS_FILE_REREAD_PCT", "0")
    get_settings.cache_clear()

    bundle = await ExecutionPlanner(capability_index=None).build(_input())

    step = bundle.steps[0]
    assert step.tool_name is None
    assert step.strategy == "reason_only"
    assert step.requires_tool_call is False


@pytest.mark.asyncio()
async def test_plural_thread_ask_plans_one_step_for_the_whole_set() -> None:
    """«Сравни оба файла»: the step covers every file; the worker expands it to N reads.

    The planner cannot know N — file identity is resolved in the application layer,
    never by the LLM or a pure planner — so plurality is expressed on the step and
    expanded by the worker path.
    """
    bundle = await ExecutionPlanner(capability_index=None).build(
        _input(user_text="сравни оба файла из этого чата", attachment_scope="all")
    )

    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
    assert step.requires_tool_call is True
    assert "every file" in step.rationale
    assert "Outcome checklist" in step.rationale


@pytest.mark.asyncio()
async def test_singular_thread_ask_keeps_a_single_document_rationale() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(_input(attachment_scope="auto"))

    step = bundle.steps[0]
    assert step.tool_name == "read_attachment"
    assert "every file" not in step.rationale
