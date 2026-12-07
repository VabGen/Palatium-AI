"""Golden cutover: AnswerSource owns the world (ADR 0032 / SPEC-008 W5).

No LLM. Continuity → Planner chain for alive EDMS misroute symptoms.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import ContinuityPolicy

_NOW = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)


def _intent(**overrides: object) -> IntentClassifierOutput:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "requires_mcp": True,
        "grounding": "optional",
        "confidence": 0.9,
        "reasoning": "golden-w5",
    }
    payload.update(overrides)
    return IntentClassifierOutput(**payload)  # type: ignore[arg-type]


def _planner_input(*, user_text: str, answer_source: str, file_reference: str, requires_mcp: bool) -> ContextWeaverInput:
    return ContextWeaverInput(
        task_id="golden-w5",
        user_text=user_text,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="w5",
        requires_mcp=requires_mcp,
        has_attachment_context=False,
        file_reference=file_reference,  # type: ignore[arg-type]
        answer_source=answer_source,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _enable_file_reread(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.core.config import get_settings

    monkeypatch.setenv("ATTACHMENTS_FILE_REREAD_PCT", "100")
    get_settings.cache_clear()


def test_s1_attributive_counterparty_is_edms_source_card_not_thread_file() -> None:
    """Alive: «документ с контрагентом» + uploads → edms + clarify-source, not Select files."""
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(),
        user_text="найди документ с контрагентом 10 гор",
        has_thread_files=True,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.file_reference != "thread_file"
    assert eff.clarify_answer_source is True
    assert eff.requires_user_choice is True
    assert eff.task_kind == "clarification_needed"


def test_s2_sed_cue_after_name_miss_binds_edms_not_reread() -> None:
    """Alive: «ищи в СЭД» after named_file_absent → edms_corpus; planner ≠ read_attachment."""
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="найди документ с контрагентом",
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(
                thread_id="t1",
                role="assistant",
                content="Файл не найден",
                seq=1,
                created_at=_NOW,
            ),
        ),
        limit=12,
    )
    ctx = ContextualizerOutput(
        rewritten_query="ищи в СЭД",
        continuation_kind="answer",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="corr",
    )
    eff = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=_intent(file_reference="thread_file"),
        user_text="ищи в СЭД",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.file_reference != "thread_file"
    assert eff.clarify_answer_source is False
    assert eff.requires_mcp is True


@pytest.mark.asyncio()
async def test_s2_planner_never_read_attachment_for_edms() -> None:
    from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
    from tests.conftest import FakeMCPRegistry

    index = MCPCapabilityIndex(FakeMCPRegistry())
    bundle = await ExecutionPlanner(capability_index=index).build(
        _planner_input(
            user_text="ищи в СЭД",
            answer_source="edms_corpus",
            file_reference="thread_file",
            requires_mcp=True,
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("edms", "search_documents")
    assert (step.server_name, step.tool_name) != ("platform", "read_attachment")


def test_s3_reject_local_is_edms() -> None:
    """Alive: «не файлы а в СЭД» → edms_corpus, never thread_file stem «сэд»."""
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(file_reference="thread_file"),
        user_text="да не файлы а в СЭД",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.file_reference != "thread_file"


def test_s6_identity_is_memory_facts_with_uploads() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(task_kind="identity_question", requires_mcp=False, grounding="none"),
        user_text="что ты знаешь обо мне",
        has_thread_files=True,
    )
    assert eff.answer_source == "memory_facts"
    assert eff.file_reference != "thread_file"
    assert eff.clarify_answer_source is False


@pytest.mark.asyncio()
async def test_s8_thread_attachments_still_rereads() -> None:
    """Local named re-read remains when Continuity bound thread_attachments."""
    bundle = await ExecutionPlanner(capability_index=None).build(
        _planner_input(
            user_text="перечитай файл заявление",
            answer_source="thread_attachments",
            file_reference="thread_file",
            requires_mcp=True,
        )
    )
    step = bundle.steps[0]
    assert (step.server_name, step.tool_name) == ("platform", "read_attachment")
