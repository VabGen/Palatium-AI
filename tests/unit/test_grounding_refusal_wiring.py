"""Wiring for I2: the seam is only real if the graph obeys it.

Three joins can come apart silently — the worker node writing the reason, the router honouring
it, and the Formatter rendering it without a model call. Each is pinned here separately, because
a green ``decide_after_worker`` proves nothing if the next node ignores its verdict.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration import nodes
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import (
    GROUNDING_REQUIRED_NO_EVIDENCE,
    ResearcherInput,
    ResearcherOutput,
    ResearcherTaskResult,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent


def _coverage(*, findings: int) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=4,
        units_read=3,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _measured(*, findings: bool) -> WorkerResult:
    if not findings:
        return WorkerResult(
            status="no_evidence",
            missing=("evidence_quotes_not_verbatim",),
            # 3 of 4 pages is a partial read; the coverage line is only lawful there.
            read_complete=False,
            coverage=_coverage(findings=0),
        )
    finding = Finding(
        claim="Срок хранения не указан",
        kind="gap",
        evidence=(Evidence(attachment_id=uuid4(), quote="Срок хранения в договоре не указан."),),
    )
    return WorkerResult(
        status="success",
        findings=(finding,),
        read_complete=False,
        coverage=_coverage(findings=1),
    )


def _intent(*, grounding: str) -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding=grounding,  # type: ignore[arg-type]
        grounding_reason="test",
        reasoning="test",
    )


def _router_state(**extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "что в моём файле?",
        "response_locale": "ru-RU",
    }
    state.update(extra)
    return state


def test_router_sends_an_unsupported_answer_straight_to_formatter() -> None:
    state = _router_state(refusal_reason=GROUNDING_REQUIRED_NO_EVIDENCE)
    assert nodes.route_after_worker(state) == nodes.GRAPH_NODE_FORMATTER  # type: ignore[arg-type]


def test_router_keeps_clarification_on_the_existing_path() -> None:
    """Clarification already ends at the Formatter via ``route_after_critic`` — not re-routed here."""
    state = _router_state(requires_clarification=True, clarification_question="Уточните источник.")
    assert nodes.route_after_worker(state) == nodes.GRAPH_NODE_CRITIC  # type: ignore[arg-type]


def test_router_lets_a_supported_answer_through_critic() -> None:
    assert nodes.route_after_worker(_router_state()) == nodes.GRAPH_NODE_CRITIC  # type: ignore[arg-type]


def test_critic_route_renders_a_worker_refusal_instead_of_revising() -> None:
    """Safety net for paths that do reach Critic (parallel, coder, analyst)."""
    state = _router_state(refusal_reason=GROUNDING_REQUIRED_NO_EVIDENCE)
    assert nodes.route_after_critic(state) == nodes.GRAPH_NODE_FORMATTER  # type: ignore[arg-type]


def test_parallel_merge_keeps_the_measurement() -> None:
    """Dropping it would turn I2 back into self-report on the parallel path."""
    from palatium_ai.application.orchestration.agent_bridge import merge_parallel_worker_results

    measured = _measured(findings=False)
    research = ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="success",
        confidence=0.9,
        worker_result=measured,
    )
    analyst = ResearcherTaskResult(
        task_id="task-1",
        agent_role="analyst",
        status="success",
        confidence=0.9,
    )

    merged = merge_parallel_worker_results(research, analyst)

    assert merged.worker_result is measured
    assert (
        nodes.selectors.decide_after_worker(
            merged.worker_result,
            grounding="required",
        )
        == "honest_refusal"
    )


@pytest.mark.asyncio()
async def test_refusal_is_rendered_without_a_model_call() -> None:
    """The Formatter must not get a chance to restate the unsupported claim."""
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock()
    agent = MagicMock()
    agent.config.role = "formatter"
    state = _router_state(
        refusal_reason=GROUNDING_REQUIRED_NO_EVIDENCE,
        execution=ResearcherTaskResult(
            task_id="task-1",
            agent_role="researcher",
            status="success",
            confidence=0.9,
            worker_result=_measured(findings=False),
        ),
    )

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_formatter_input",
            return_value=_formatter_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock()
        update = await nodes.formatter_node(state, agent, harness)

    result = update["formatted"]
    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    # P4 Step 4: the refusal names the search that ran and a next step, and does not
    # claim the data is absent — only that this source did not confirm it.
    assert "После поиска по запрошенным полям" in text
    assert "уточните поле или приложите другой файл" in text
    assert "не найдено" in text
    assert "Прочитано: 3 из 4 страниц." in text, "the numbers are the reader's, not a model's"
    assert "Пунктов с дословным подтверждением" not in text, "no findings means no evidence axis, not '0 из 0'"
    assert result.error == GROUNDING_REQUIRED_NO_EVIDENCE
    harness.execute_with_guardrails.assert_not_called()


@pytest.mark.asyncio()
async def test_refusal_without_measurement_omits_the_coverage_line() -> None:
    """No measurement, no numbers: printing ``0 из 0`` would accuse a file nobody opened (I7)."""
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock()
    agent = MagicMock()
    agent.config.role = "formatter"
    state = _router_state(refusal_reason=GROUNDING_REQUIRED_NO_EVIDENCE)

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_formatter_input",
            return_value=_formatter_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock()
        update = await nodes.formatter_node(state, agent, harness)

    document = update["formatted"].output
    assert document is not None
    assert "После поиска по запрошенным полям" in document.plain_text()
    assert "уточните поле или приложите другой файл" in document.plain_text()
    assert "Прочитано" not in document.plain_text()


@pytest.mark.asyncio()
async def test_refusal_paints_no_searched_fields_bookkeeping() -> None:
    """P7-1E: the measured refusal names the field in a sentence, never as a metric row.

    «Искал поля: Стороны. Просмотрено фрагментов: all_read.» plus
    «Пунктов с дословным подтверждением: 0 из 2.» used to follow the refusal. The person
    now reads the scoped sentence («искомые поля не указаны — Стороны») and nothing else.
    """
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock()
    agent = MagicMock()
    agent.config.role = "formatter"
    measured = _measured(findings=False).model_copy(
        update={
            "missing": ("fields=Стороны", "evidence_quotes_not_verbatim"),
            "missing_scope": "partial_read",
        }
    )
    state = _router_state(
        refusal_reason=GROUNDING_REQUIRED_NO_EVIDENCE,
        execution=ResearcherTaskResult(
            task_id="task-1",
            agent_role="researcher",
            status="success",
            confidence=0.9,
            worker_result=measured,
        ),
    )

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_formatter_input",
            return_value=_formatter_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock()
        update = await nodes.formatter_node(state, agent, harness)

    text = update["formatted"].output.plain_text()
    for token in (
        "all_read",
        "chunks=",
        "Искал поля",
        "Searched fields",
        "Просмотрено фрагментов",
        "Пунктов с дословным подтверждением",
        "0 из ",
    ):
        assert token not in text, f"service bookkeeping reached the answer: {token!r} in {text!r}"
    assert "Стороны" in text, "the field the person asked about is still named, in prose"


def _formatter_input() -> MagicMock:
    stub = MagicMock()
    stub.task_id = "task-1"
    stub.response_locale = "ru-RU"
    stub.requires_review = False
    stub.requires_user_choice = False
    stub.underspecification_kind = "none"
    stub.context_packet.untrusted_context = ""
    stub.verbosity_budget = None
    return stub


@pytest.mark.asyncio()
async def test_researcher_node_records_the_reason_for_an_unsupported_answer() -> None:
    """The node, not the router, owns the state update — routers must stay pure."""
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        return_value=AgentOutput(
            task_id=uuid4(),
            status="success",
            confidence=0.9,
            output=ResearcherOutput(
                summary="Договор бессрочный.",
                confidence=0.9,
                measured=_measured(findings=False),
            ),
        )
    )
    agent = MagicMock()
    agent.config.role = "researcher"
    state = _router_state(routing_intent=_intent(grounding="required"))

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_researcher_input",
            return_value=_researcher_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock(thread_id="thread-1")
        update = await nodes.researcher_node(state, agent, harness)

    assert update["refusal_reason"] == GROUNDING_REQUIRED_NO_EVIDENCE
    assert "requires_clarification" not in update


@pytest.mark.asyncio()
async def test_researcher_node_leaves_a_supported_answer_alone() -> None:
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        return_value=AgentOutput(
            task_id=uuid4(),
            status="success",
            confidence=0.9,
            output=ResearcherOutput(
                summary="Срок хранения в договоре не указан.",
                confidence=0.9,
                measured=_measured(findings=True),
            ),
        )
    )
    agent = MagicMock()
    agent.config.role = "researcher"
    state = _router_state(routing_intent=_intent(grounding="required"))

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_researcher_input",
            return_value=_researcher_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock(thread_id="thread-1")
        update = await nodes.researcher_node(state, agent, harness)

    assert "refusal_reason" not in update
    assert "requires_clarification" not in update


@pytest.mark.asyncio()
async def test_researcher_node_carries_a_reason_when_the_worker_wrote_no_question() -> None:
    """S1: «a source is needed» with no summary is a typed reason, not a node-authored sentence."""
    from palatium_ai.application.agents.formatter.messages import clarification_line
    from palatium_ai.domain.agents.researcher import CLARIFICATION_SOURCE_REQUIRED

    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        return_value=AgentOutput(
            task_id=uuid4(),
            status="success",
            confidence=0.0,
            output=ResearcherOutput(
                # Whitespace passes the schema's ``min_length=1`` but says nothing: the exact
                # shape that used to fall through to the hardcoded Russian literal.
                summary=" ",
                confidence=0.0,
                cannot_answer_without_source=True,
            ),
        )
    )
    agent = MagicMock()
    agent.config.role = "researcher"
    state = _router_state(routing_intent=_intent(grounding="required"))

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_researcher_input",
            return_value=_researcher_input(),
        ),
    ):
        snapshot.from_state.return_value = MagicMock(thread_id="thread-1")
        update = await nodes.researcher_node(state, agent, harness)

    assert update["requires_clarification"] is True
    assert update["clarification_reason"] == CLARIFICATION_SOURCE_REQUIRED
    assert "clarification_question" not in update, "the node must not author the question"
    # The sentence the user sees is the locale map's, so the same state answers in English.
    assert "источник" in clarification_line("ru-RU", reason=CLARIFICATION_SOURCE_REQUIRED)
    assert "source" in clarification_line("en-US", reason=CLARIFICATION_SOURCE_REQUIRED)


def _researcher_input() -> ResearcherInput:
    """A real input, not a mock: the node serialises the packet for the agent bridge."""
    return ResearcherInput(
        task_id="task-1",
        context_packet=ContextPacket(
            task_id="task-1",
            user_text="что в моём файле?",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="reason",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                capability="attachments",
                server_name=None,
                tool_name=None,
                requires_tool_call=False,
                rationale="test",
            ),
            context_summary="thread file",
            untrusted_context="",
        ),
    )
