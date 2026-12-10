# tests/unit/test_capability_limits_answer.py

"""Refusals are typed facts, not model inventions (I7, ADR 0045 § planner).

The defect: an ask for data the assistant cannot reach (a bucket object, a raw SQL answer)
came back with invented causes — «security policy», «clean slate» — and an invented next
step («attach the file»). The prompt at that time said only «tool results that were not
executed are unavailable — say so», leaving both the *reason* and the *reach* to the model.

The fix has two halves, and this file pins both:

1. the planner types the cause (``ReasonOnlyCause``), so no component re-derives it;
2. the writer is handed the role's real reach — ``AgentConfig.allowed_tools`` ∩ pinned
   registry — instead of being asked about its own limits.

No model is called: the assertions are over the assembled prompt and the turn payload,
which is where a fabricated reason is either seeded or forbidden.
"""

from __future__ import annotations

import json

from types import SimpleNamespace
from typing import get_args
from uuid import UUID

import pytest

from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.llm_research import run_llm_research
from palatium_ai.application.agents.researcher.prompts import (
    RESEARCHER_SYSTEM_PROMPT,
    render_capability_facts,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.mcp.tool_policy import _PLATFORM_INPUT_SCHEMAS, iter_platform_pins
from palatium_ai.domain.policies.tool_capabilities import (
    CAPABILITY_GROUP_LABELS,
    CAPABILITY_GROUPS,
    CapabilityLimitsPolicy,
    ReasonOnlyCause,
    capability_group_for,
    capability_groups_for,
    reachable_capability_groups,
    suggested_capability_group,
)

_TASK_ID = UUID("11111111-2222-4333-8444-555555555555")
_MINIO_ASK = "достань объект palatium-reports/final.xlsx из MinIO и покажи, что внутри"
_SQL_ASK = "выполни SQL: select count(*) from users where deleted_at is null"


class _CaptureHarness:
    """Records the messages the researcher would send; never answers a model."""

    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    async def call_llm(self, _config: object, messages: list[object], **_kwargs: object) -> SimpleNamespace:
        self.calls.append(list(messages))
        return SimpleNamespace(content=json.dumps({"summary": "ok", "confidence": 0.9, "sources_used": []}, ensure_ascii=False))

    def system_text(self) -> str:
        return str(getattr(self.calls[-1][0], "content", ""))

    def user_payload(self) -> dict[str, object]:
        return json.loads(str(getattr(self.calls[-1][-1], "content", "")))


def _packet(
    *,
    user_text: str,
    strategy: str = "reason_only",
    cause: ReasonOnlyCause | None = "no_matching_tool",
    answer_source: str = "none",
    task_kind: str = "knowledge_request",
) -> ContextPacket:
    return ContextPacket(
        task_id="t-capability",
        user_text=user_text,
        task_kind=task_kind,  # type: ignore[arg-type]  # тест называет литерал по имени
        answer_source=answer_source,  # type: ignore[arg-type]  # см. выше
        route="researcher",
        route_plan="answer from reachable capabilities",
        requires_mcp=True,
        execution_plan=ToolExecutionPlan(
            strategy=strategy,  # type: ignore[arg-type]  # тест называет литерал по имени
            requires_tool_call=False,
            rationale="no tool reaches the named source",
            reason_only_cause=cause,
        ),
        context_summary="unreachable source ask",
    )


async def _assembled(
    *,
    user_text: str = _MINIO_ASK,
    strategy: str = "reason_only",
    cause: ReasonOnlyCause | None = "no_matching_tool",
    config: object = RESEARCHER_CONFIG,
    answer_source: str = "none",
    task_kind: str = "knowledge_request",
) -> _CaptureHarness:
    harness = _CaptureHarness()
    await run_llm_research(
        config=config,  # type: ignore[arg-type]
        harness=harness,  # type: ignore[arg-type]
        tool_executor=object(),  # type: ignore[arg-type]
        mcp_registry=None,
        mcp_tool_call_repository=None,
        task_input=ResearcherInput(
            task_id="t-capability",
            context_packet=_packet(
                user_text=user_text,
                strategy=strategy,
                cause=cause,
                answer_source=answer_source,
                task_kind=task_kind,
            ),
        ),
        context=AgentContext(thread_id="thread-capability", user_id="user-1"),
        skill_catalog="",
        task_id=_TASK_ID,
        agent_role="researcher",
    )
    return harness


# --- the facts themselves ---------------------------------------------------


def test_reachable_groups_are_the_role_acl_intersected_with_pinned_tools() -> None:
    """Researcher's ACL is the only source; a group it cannot call is not advertised."""
    groups = reachable_capability_groups(RESEARCHER_CONFIG.allowed_tools)

    assert groups == ("edms", "knowledge", "memory", "attachments", "graph", "skills", "web", "analytics")
    # ``code_execute`` is pinned but not in the Researcher ACL: raw SQL/сандбокс — не его путь.
    assert "code" not in groups


def test_an_allow_list_entry_without_a_pin_is_not_advertised() -> None:
    """An ACL key that runs nowhere must not reach the prompt (fail closed)."""
    assert reachable_capability_groups(("mcp:edms.search_documents",), registered=frozenset()) == ()
    assert reachable_capability_groups(
        ("mcp:edms.search_documents",),
        registered=frozenset({"mcp:edms.search_documents"}),
    ) == ("edms",)


def test_non_tool_acl_entries_are_not_advertised() -> None:
    """``skill:<name>`` and malformed keys are procedural text or typos, never a capability."""
    assert capability_group_for("skill:contract_review") is None
    assert capability_group_for("mcp:edms") is None
    assert capability_group_for("mcp:.search") is None
    assert capability_groups_for(("skill:contract_review", "mcp:nosuch.tool", "mcp:platform.unnamed")) == ()


def test_every_pinned_platform_tool_is_classified() -> None:
    """A new platform tool without a family would silently vanish from the answer."""
    unclassified = [name for name in _PLATFORM_INPUT_SCHEMAS if capability_group_for(f"mcp:platform.{name}") is None]

    assert unclassified == []
    groups = {capability_group_for(key) for key, _ in iter_platform_pins()}
    assert None not in groups, "every pinned tool must map to a user-facing family"


def test_the_capability_refusal_policy_is_narrow() -> None:
    """Only «no allowed tool reaches this source» licenses a capability statement."""
    assert CapabilityLimitsPolicy.answers_for_unreachable_source("no_matching_tool") is True
    for cause in get_args(ReasonOnlyCause):
        if cause == "no_matching_tool":
            continue
        assert CapabilityLimitsPolicy.answers_for_unreachable_source(cause) is False


def test_the_suggestion_follows_the_turn_axes_not_a_fixed_order() -> None:
    """No global «EDMS first»: the world *this turn declared* picks the group, or nothing."""
    reach = reachable_capability_groups(RESEARCHER_CONFIG.allowed_tools)

    assert suggested_capability_group(answer_source="edms_corpus", task_kind="", reachable=reach) == "edms"
    assert suggested_capability_group(answer_source="knowledge_corpus", task_kind="", reachable=reach) == "knowledge"
    assert suggested_capability_group(answer_source="thread_attachments", task_kind="", reachable=reach) == "attachments"
    assert suggested_capability_group(answer_source="memory_facts", task_kind="", reachable=reach) == "memory"
    # No declared world («none» is the wire default) → the planner's own kind decides.
    assert suggested_capability_group(answer_source="none", task_kind="knowledge_request", reachable=reach) == "knowledge"
    # Nothing matches at all → no pick; the answer lists the groups instead of recommending one.
    assert suggested_capability_group(answer_source="none", task_kind="general_request", reachable=reach) is None
    # A declared world the role cannot reach is never swapped for a reachable one.
    assert suggested_capability_group(answer_source="edms_corpus", task_kind="", reachable=("knowledge",)) is None


# --- what the writer is told ------------------------------------------------


@pytest.mark.asyncio()
async def test_minio_ask_receives_the_declared_world_and_its_real_reach() -> None:
    """The answer may name EDMS because this role really has EDMS tools — and nothing else."""
    harness = await _assembled(user_text=_MINIO_ASK)
    system = harness.system_text()

    assert "CAPABILITY FACTS" in system
    assert "- reachable_capability_groups: EDMS / СЭД" in system
    # ``knowledge_request`` is the planner's own axis: it routes to search_knowledge, so the
    # suggested action is the knowledge base — not a document search picked by preference.
    assert f"- suggested_action: {CAPABILITY_GROUP_LABELS['knowledge']}" in system
    # An honest next step exists that is a real capability, not «attach the file» only.
    assert "files attached to this thread" in system


@pytest.mark.asyncio()
async def test_the_suggestion_is_the_world_the_turn_declared() -> None:
    """A declared EDMS world suggests СЭД; an attachment world suggests the thread files."""
    harness = await _assembled(answer_source="edms_corpus")
    assert f"- suggested_action: {CAPABILITY_GROUP_LABELS['edms']}" in harness.system_text()

    harness = await _assembled(answer_source="thread_attachments")
    assert f"- suggested_action: {CAPABILITY_GROUP_LABELS['attachments']}" in harness.system_text()


@pytest.mark.asyncio()
async def test_no_matching_world_does_not_force_a_choice() -> None:
    """With no matching axis the block says «none» and leaves the pick to the user."""
    harness = await _assembled(answer_source="none", task_kind="general_request")

    suggested_line = next(line for line in harness.system_text().splitlines() if line.startswith("- suggested_action:"))
    assert "none" in suggested_line
    assert "let the user choose" in suggested_line


@pytest.mark.asyncio()
async def test_sql_ask_does_not_advertise_a_sandbox_the_role_lacks() -> None:
    """No SQL tool exists for Researcher: the fact block must say so, not imply it can run code."""
    harness = await _assembled(user_text=_SQL_ASK)
    system = harness.system_text()

    reachable_line = next(line for line in system.splitlines() if line.startswith("- reachable_capability_groups:"))
    unreachable_line = next(line for line in system.splitlines() if line.startswith("- not_reachable_capability_groups:"))
    assert "sandboxed code execution" not in reachable_line
    assert "sandboxed code execution" in unreachable_line


@pytest.mark.asyncio()
async def test_the_typed_cause_travels_in_the_turn_payload_not_only_in_prose() -> None:
    harness = await _assembled()
    payload = harness.user_payload()

    assert payload["tool_execution"] == {"strategy": "reason_only", "reason_only_cause": "no_matching_tool"}


@pytest.mark.asyncio()
async def test_a_turn_with_a_real_tool_call_carries_no_capability_facts() -> None:
    """The block explains a turn that owed no tool call; a retrieval turn does not need it."""
    harness = await _assembled(strategy="retrieve_then_reason", cause=None)

    assert "- reachable_capability_groups:" not in harness.system_text()
    assert "- suggested_action:" not in harness.system_text()
    assert "tool_execution" not in harness.user_payload()


@pytest.mark.asyncio()
async def test_facts_follow_the_config_not_the_researcher_default() -> None:
    """A narrower role must not hear about tools another role owns."""
    narrow = RESEARCHER_CONFIG.model_copy(update={"allowed_tools": ("mcp:edms.search_documents",)})
    harness = await _assembled(config=narrow)

    reachable_line = next(
        line for line in harness.system_text().splitlines() if line.startswith("- reachable_capability_groups:")
    )
    assert reachable_line == "- reachable_capability_groups: EDMS / СЭД (documents, employees, tasks)"


def test_the_prompt_forbids_invented_refusal_causes() -> None:
    """The old sentence left the cause to the model; the replacement bans fabrication."""
    prompt = " ".join(RESEARCHER_SYSTEM_PROMPT.split())
    facts = " ".join(render_capability_facts(CAPABILITY_GROUPS).split())

    assert "unavailable — say so; do not invent them" not in prompt
    assert "the reason is recorded in the turn payload, never invented" in prompt
    assert "Never explain a missing capability with security policy" in facts
    assert "fabricated (I7)" in facts


def test_render_is_deterministic_for_one_turn_axes() -> None:
    """Same reach + same axes → same bytes: the fact block stays cacheable per shape."""
    groups = reachable_capability_groups(RESEARCHER_CONFIG.allowed_tools)

    assert render_capability_facts(groups, answer_source="edms_corpus") == render_capability_facts(
        groups, answer_source="edms_corpus"
    )
    assert render_capability_facts(()).startswith("---\nCAPABILITY FACTS")
