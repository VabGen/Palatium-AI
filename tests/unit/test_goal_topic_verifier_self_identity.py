"""P8 step 4 / seam 3b: a self-identity ask is not revised toward an open document goal.

Live failure this pins (P8 ``d13_roles`` / ``thread_files``, 5/5): after a document turn,
«мои роли» was answered correctly by ``get_current_user`` («Вот ваши роли: …»), the open
document goal («посмотри документы по сделке») was lexically absent from that draft, the
goal-topic verifier called it a drift and the revision hint rewrote the turn into the
previous document analysis. Route precedence says the self-card answer is this turn's
answer, so the verifier must not judge it by the goal's terms.
"""

from __future__ import annotations

from typing import Any

from palatium_ai.application.orchestration.nodes import (
    _route_goal_topic_revision,
    _topic_verifier_applies,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.context_weaver import ContextWeaverOutput, ContextWeaverTaskResult
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherOutput, ResearcherTaskResult
from palatium_ai.domain.mcp.models import ExecutionPlanBundle, ToolExecutionPlan
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.turn.task_state import TaskState

_DOC_GOAL = "Прикладываю документы по сделке — посмотри их, пожалуйста."


def _plan() -> ToolExecutionPlan:
    return ToolExecutionPlan(
        strategy="direct_tool_call",
        capability="are",
        server_name="edms",
        tool_name="get_current_user",
        requires_tool_call=True,
        rationale="self card",
    )


def _bundle() -> ContextWeaverTaskResult:
    plan = _plan()
    packet = ContextPacket(
        task_id="t1",
        user_text="мои роли",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="call get_current_user",
        requires_mcp=True,
        execution_plan=plan,
        context_summary="self card",
    )
    return ContextWeaverTaskResult(
        task_id="t1",
        agent_role="context_enricher",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=ContextWeaverOutput(
            context_packet=packet,
            execution_bundle=ExecutionPlanBundle(
                selected_strategy="direct_tool_call",
                requires_tool_call=True,
                steps=(plan,),
            ),
        ),
    )


def _state(user_text: str, *, summary: str) -> dict[str, Any]:
    return {
        "task_id": "t1",
        "thread_id": "th-1",
        "user_text": user_text,
        "classification": IntentTaskResult(
            task_id="t1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="knowledge_request",
                requires_mcp=True,
                confidence=0.9,
                reasoning="self identity",
            ),
        ),
        "routing_intent": EffectiveRoutingIntent(
            task_kind="knowledge_request",
            requires_mcp=True,
            grounding="optional",
            reasoning="self identity",
        ),
        "context_bundle": _bundle(),
        "task_state": TaskState(
            thread_id="th-1",
            user_goal=_DOC_GOAL,
            key_terms=("документы", "сделке", "посмотри"),
        ),
        "execution": ResearcherTaskResult(
            task_id="t1",
            agent_role="researcher",
            status="success",
            confidence=1.0,
            requires_review=False,
            output=ResearcherOutput(summary=summary, confidence=1.0),
        ),
    }


_ROLES_ANSWER = "Вот ваши роли в системе:\n\n1. Делопроизводитель\n2. Пользователь СЭД\n3. Согласующий"


def test_goal_topic_verifier_skips_a_self_identity_ask() -> None:
    """The correct roles draft must not be judged by the open document goal's terms."""
    assert _topic_verifier_applies(_state("мои роли", summary=_ROLES_ANSWER)) is False


def test_goal_topic_revision_is_not_minted_for_a_self_identity_ask() -> None:
    """No revision hint → Formatter keeps the worker's roles answer (no prior doc rewrite)."""
    assert _route_goal_topic_revision(_state("мои роли", summary=_ROLES_ANSWER)) is None


def test_goal_topic_verifier_still_judges_a_document_draft() -> None:
    """Control: the same skeleton on a document ask keeps the verifier active."""
    drifted = "Условия форс-мажора и порядок расторжения."
    assert _topic_verifier_applies(_state("посмотри документы по сделке", summary=drifted)) is True
    assert _route_goal_topic_revision(_state("посмотри документы по сделке", summary=drifted)) == "quality_revision"
