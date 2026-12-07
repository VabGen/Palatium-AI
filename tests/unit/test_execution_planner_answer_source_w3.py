"""W3: ExecutionPlanner tool set follows Continuity answer_source (ADR 0032 / SPEC-008)."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.policies.continuity import ContinuityPolicy


@pytest.fixture(autouse=True)
def _enable_file_reread(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.core.config import get_settings

    monkeypatch.setenv("ATTACHMENTS_FILE_REREAD_PCT", "100")
    get_settings.cache_clear()


def _planner_input(**overrides: object) -> ContextWeaverInput:
    payload: dict[str, object] = {
        "task_id": "w3",
        "user_text": "перечитай файл",
        "task_kind": "knowledge_request",
        "route": "researcher",
        "route_plan": "w3",
        "requires_mcp": True,
        "has_attachment_context": False,
        "file_reference": "thread_file",
        "answer_source": "thread_attachments",
    }
    payload.update(overrides)
    return ContextWeaverInput(**payload)  # type: ignore[arg-type]


def _intent(**overrides: object) -> IntentClassifierOutput:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "requires_mcp": False,
        "grounding": "optional",
        "confidence": 0.9,
        "reasoning": "w3",
    }
    payload.update(overrides)
    return IntentClassifierOutput(**payload)  # type: ignore[arg-type]


@pytest.mark.asyncio()
async def test_s2_edms_source_skips_read_attachment() -> None:
    """S2: explicit EDMS cue → edms_corpus → never platform.read_attachment."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(
            user_text="ищи в СЭД",
            answer_source="edms_corpus",
            file_reference="thread_file",
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")


@pytest.mark.asyncio()
async def test_s3_reject_local_edms_skips_read_attachment() -> None:
    """S3: reject-local → edms_corpus → discovery/MCP path, not local reread."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(
            user_text="да не файлы а в СЭД",
            answer_source="edms_corpus",
            file_reference="none",
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")


@pytest.mark.asyncio()
async def test_knowledge_corpus_skips_forced_reread() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(
            user_text="найди в базе знаний",
            answer_source="knowledge_corpus",
            file_reference="thread_file",
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")


@pytest.mark.asyncio()
async def test_thread_attachments_still_rereads() -> None:
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(answer_source="thread_attachments", file_reference="thread_file")
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")


def test_continuity_edms_forces_requires_mcp() -> None:
    """W3/W4: explicit EDMS cue binds edms_corpus + requires_mcp (no source card)."""
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(requires_mcp=False),
        user_text="ищи в СЭД контрагента 10 гор",
        has_thread_files=True,
        thread_file_named=False,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.requires_mcp is True
    assert eff.file_reference != "thread_file"
    assert eff.clarify_answer_source is False


@pytest.mark.asyncio()
async def test_continuity_to_planner_s2_no_reread() -> None:
    """End-to-end Continuity → Planner: S2 cue never binds read_attachment."""
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(file_reference="thread_file"),
        user_text="ищи в СЭД",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert eff.answer_source == "edms_corpus"
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(
            user_text="ищи в СЭД",
            answer_source=eff.answer_source,
            file_reference=eff.file_reference,
            requires_mcp=eff.requires_mcp,
        )
    )
    assert (bundle.steps[0].server_name, bundle.steps[0].tool_name) != (
        "platform",
        "read_attachment",
    )
