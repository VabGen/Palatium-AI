"""Expand repair spends at most one extra LLM call under knowledge_request ceiling."""

from __future__ import annotations

from time import monotonic
from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.agents.researcher.expand_repair import (
    apply_expand_gate,
    can_afford_expand_repair,
    expand_requested,
)
from palatium_ai.application.orchestration.policy import load_policy
from palatium_ai.application.services.turn_budget_guard import turn_budget_slot
from palatium_ai.domain.agents.researcher import ResearcherOutput
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy
from palatium_ai.domain.policies.turn_budget import TurnBudget

_FILE = (
    "Стороны: ООО «Альфа» и ООО «Бета».\n"
    "Срок поставки: 30 календарных дней.\n"
    "Ответственность: 0,1 % в день, не более 10 % суммы.\n"
)
_PRIOR = "ООО «Альфа» и ООО «Бета». 30 календарных дней. 0,1 % в день."
_BAD = "Паспорт договора. Тип документа: поставка (синтетический). Поставщик и покупатель."
_GOOD = (
    "Срок поставки 30 календарных дней означает, что отгрузка должна уложиться "
    "в этот календарный интервал, указанный в тексте.\n"
    "Ответственность 0,1 % в день начисляется за каждый день и ограничена "
    "потолком не более 10 % суммы — дальше пеня по тексту не растёт.\n"
)


@pytest.mark.asyncio()
async def test_expand_repair_succeeds_on_second_pass() -> None:
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    repaired = ResearcherOutput(summary=_GOOD, confidence=0.9, sources_used=("attachment:fence",))
    repair = AsyncMock(return_value=repaired)

    out, outcome, kind = await apply_expand_gate(
        output=first,
        prior_answer=_PRIOR,
        file_body=_FILE,
        locale="ru-RU",
        repair_call=repair,
    )

    assert outcome == "repaired"
    assert kind == "explain"
    assert out.summary == _GOOD
    repair.assert_awaited_once()
    hint = repair.await_args.args[0]
    assert "EXPAND_REPAIR:" in hint


@pytest.mark.asyncio()
async def test_expand_extractive_repair_when_llm_still_bad() -> None:
    """LLM invent stays bad → deterministic extractive is its own outcome (not repaired)."""
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    still_bad = ResearcherOutput(summary=_BAD + " ещё раз", confidence=0.7, sources_used=("attachment:fence",))
    repair = AsyncMock(return_value=still_bad)

    out, outcome, kind = await apply_expand_gate(
        output=first,
        prior_answer=_PRIOR,
        file_body=_FILE,
        locale="ru-RU",
        repair_call=repair,
    )

    assert outcome == "extractive"
    assert kind == "extractive"
    assert "Раскрытие" in (out.summary or "")
    assert "Альфа" in (out.summary or "")
    assert "Углубление недоступно" not in (out.summary or "")


@pytest.mark.asyncio()
async def test_expand_extractive_when_repair_llm_raises() -> None:
    """Gateway/LLM errors on repair must not abort the gate — extractive still runs."""
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    repair = AsyncMock(side_effect=RuntimeError("System message must be at the beginning"))

    out, outcome, kind = await apply_expand_gate(
        output=first,
        prior_answer=_PRIOR,
        file_body=_FILE,
        locale="ru-RU",
        repair_call=repair,
    )

    assert outcome == "extractive"
    assert kind == "extractive"
    assert "Раскрытие" in (out.summary or "")
    repair.assert_awaited_once()


@pytest.mark.asyncio()
async def test_expand_degrades_when_extractive_also_impossible() -> None:
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    still_bad = ResearcherOutput(summary=_BAD + " ещё раз", confidence=0.7, sources_used=("attachment:fence",))
    repair = AsyncMock(return_value=still_bad)

    out, outcome, kind = await apply_expand_gate(
        output=first,
        prior_answer=_PRIOR,
        file_body="",
        locale="ru-RU",
        repair_call=repair,
    )

    assert outcome == "degraded"
    assert kind is None
    assert "Углубление недоступно" in (out.summary or "")


def test_knowledge_request_ceiling_fits_expand_repair() -> None:
    """Expand overlay raises ceilings; base knowledge_request stays tighter."""
    from palatium_ai.application.orchestration.policy import turn_policy_for_transformation

    table = load_policy()
    row = table.intents["knowledge_request"]
    assert row.max_llm_calls == 4
    assert row.latency_budget_ms == 15_000
    expand = turn_policy_for_transformation("knowledge_request", "expand")
    # intent + researcher + formatter + optional critic/revision = up to 5; repair needs +1.
    assert expand.max_llm_calls >= 6
    assert expand.latency_budget_ms >= 25_000


def test_expand_repair_blocked_when_calls_exhausted() -> None:
    table = load_policy()
    row = table.intents["knowledge_request"]
    budget = TurnBudget(
        max_llm_calls=row.max_llm_calls,
        latency_budget_ms=row.latency_budget_ms,
        max_cost_usd=0.03,
        started_at_monotonic=monotonic(),
    )
    from palatium_ai.core.observability.turn_tokens import turn_token_usage

    with turn_budget_slot(started_at_monotonic=budget.started_at_monotonic) as slot:
        slot.budget = budget
        slot.enforcement = "enforce"
        with turn_token_usage() as collector:
            for _ in range(row.max_llm_calls):
                collector.note_attempt()
            assert can_afford_expand_repair() is False


def test_degraded_answer_is_not_prior_retell() -> None:
    degraded = ExpandAnswerPolicy.degraded_answer(_FILE, locale="ru-RU")
    assert "Паспорт" not in degraded
    # Plain ``1.`` — not ``[1]`` cite chips (non-interactive dangling citations).
    assert "1." in degraded
    assert "[1]" not in degraded


def test_expand_requested_by_transformation_axis() -> None:
    assert expand_requested((), transformation="expand") is True
    assert expand_requested(("retrieve",), transformation="none") is False
    assert expand_requested(("expand",), transformation="none") is True


def test_researcher_handoff_allows_transformation_scalar() -> None:
    """Continuity ``transformation`` must pass W7.1 allow-list or expand gate never runs."""
    from palatium_ai.application.orchestration.agent_bridge import researcher_to_agent_input
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.agents.researcher import ResearcherInput
    from palatium_ai.domain.mcp.models import ToolExecutionPlan
    from palatium_ai.domain.policies.subagent_context import assert_fresh_handoff_context

    packet = ContextPacket(
        task_id="t1",
        user_text="подробнее",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="expand",
        requires_mcp=False,
        candidate_capabilities=("expand",),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="expand",
        ),
        context_summary="expand",
    )
    agent_input = researcher_to_agent_input(
        ResearcherInput(
            task_id="t1",
            context_packet=packet,
            transformation="expand",
            refers_to_prior=True,
            raw_user_text="раскажи подробнее про неустойку",
        ),
        trace_id="t",
        thread_id="th",
    )
    assert agent_input.context.get("transformation") == "expand"
    assert agent_input.context.get("refers_to_prior") == "true"
    assert agent_input.context.get("raw_user_text") == "раскажи подробнее про неустойку"
    assert assert_fresh_handoff_context(agent_input.context) == []


@pytest.mark.asyncio()
async def test_maybe_apply_expand_gate_runs_on_document_analysis_when_prior_bound() -> None:
    """SPEC-008 S5: analysis shape no longer skips Continuity expand."""
    from uuid import uuid4

    from palatium_ai.application.agents.researcher.llm_research import maybe_apply_expand_gate
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.agents.researcher import ResearcherInput
    from palatium_ai.domain.mcp.models import ToolExecutionPlan

    packet = ContextPacket(
        task_id="t1",
        user_text="подробнее",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="expand",
        requires_mcp=False,
        response_shape="document_analysis",
        candidate_capabilities=("expand",),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="expand",
        ),
        context_summary="expand",
        untrusted_context=_FILE,
    )
    task = ResearcherInput(
        task_id="t1",
        context_packet=packet,
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
        raw_user_text="подробнее",
    )
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    out = await maybe_apply_expand_gate(
        output=first,
        task_input=task,
        fence_body=_FILE,
        synthesize=None,
        task_id=uuid4(),
    )
    assert "Углубление недоступно" in (out.summary or "") or "Раскрытие" in (out.summary or "")
    assert "Альфа" in (out.summary or "")


@pytest.mark.asyncio()
async def test_maybe_apply_expand_gate_skips_first_pass_analysis() -> None:
    from uuid import uuid4

    from palatium_ai.application.agents.researcher.llm_research import maybe_apply_expand_gate
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.agents.researcher import ResearcherInput
    from palatium_ai.domain.mcp.models import ToolExecutionPlan

    packet = ContextPacket(
        task_id="t1",
        user_text="полный разбор",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="expand",
        requires_mcp=False,
        response_shape="document_analysis",
        candidate_capabilities=("expand",),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="expand",
        ),
        context_summary="expand",
        untrusted_context=_FILE,
    )
    task = ResearcherInput(
        task_id="t1",
        context_packet=packet,
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=False,
    )
    first = ResearcherOutput(summary=_BAD, confidence=0.8, sources_used=("attachment:fence",))
    out = await maybe_apply_expand_gate(
        output=first,
        task_input=task,
        fence_body=_FILE,
        synthesize=None,
        task_id=uuid4(),
    )
    assert out.summary == _BAD


@pytest.mark.asyncio()
async def test_focused_degraded_collapses_to_extractive_high_confidence() -> None:
    """Focused ask that fails invent inspect must not ship @0.55 (quality_review HITL)."""
    first = ResearcherOutput(summary=_BAD, confidence=0.4, sources_used=("attachment:fence",))
    still_bad = ResearcherOutput(summary=_BAD + " ещё", confidence=0.4, sources_used=("attachment:fence",))
    repair = AsyncMock(return_value=still_bad)

    out, outcome, kind = await apply_expand_gate(
        output=first,
        prior_answer=_PRIOR,
        file_body=_FILE,
        locale="ru-RU",
        repair_call=repair,
        ask="подробнее про Альфа",
    )

    assert outcome == "extractive"
    assert kind == "extractive"
    assert out.confidence >= 0.7
    assert "Углубление недоступно" not in (out.summary or "")
    assert "Альфа" in (out.summary or "")


def test_expand_fragments_prefer_raw_ask_over_rewrite() -> None:
    """Ballooned rewrite without the topic token must not steer fragment ranking."""
    from palatium_ai.application.agents.researcher.llm_research import _researcher_user_payload
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.agents.researcher import ResearcherInput
    from palatium_ai.domain.mcp.models import ToolExecutionPlan

    fence = (
        "ДОГОВОР ОКАЗАНИЯ УСЛУГ № 15/2026\nг. Минск\nЗа просрочку оплаты установлена неустойка 0,1 % от суммы за каждый день.\n"
    )
    packet = ContextPacket(
        task_id="t1",
        user_text="раскрой условия договора подробнее по всем пунктам сторон и сроков",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="expand",
        requires_mcp=False,
        candidate_capabilities=("expand",),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="expand",
        ),
        context_summary="expand",
        untrusted_context=fence,
    )
    task = ResearcherInput(
        task_id="t1",
        context_packet=packet,
        transformation="expand",
        prior_context="Кратко: стороны и неустойка.",
        raw_user_text="подробнее про неустойку",
    )
    payload = _researcher_user_payload(
        task,
        grounding_degraded=False,
        fence_body=fence,
    )
    fragments = str(payload.get("numbered_file_fragments") or "")
    assert "неустойка" in fragments.casefold()
    assert "ДОГОВОР ОКАЗАНИЯ" not in fragments
