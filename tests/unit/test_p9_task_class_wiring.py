# tests/unit/test_p9_task_class_wiring.py

"""P9 C2/C3 (SPEC-009): the class reaches the worker and narrows P4, nothing else.

The owner's three control scenarios are *non-extraction* asks:

* D05 «Анализ рисков по договору» → ``analysis``;
* D06 «Заявление на соответствие законодательству РБ» → ``legal_check``;
* D11 «Полный разбор файла» → ``analysis``.

Before the axis, every number the model wrote in those answers was compared with the file,
and a value the file "lacked" replaced the whole answer with a findings dump or a refusal.
The tests below pin both halves: the class travels from the classifier to the worker input,
and only a *trusted* ``extraction`` may answer from the deterministic findings path.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from palatium_ai.application.agents.researcher.llm_research import value_grounded_fence_output
from palatium_ai.application.orchestration.node_inputs import build_researcher_input
from palatium_ai.application.orchestration.selectors import resolved_task_class, resolved_task_class_confidence
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.task_class import TaskClassPolicy

#: D05 / D06 / D11 — the classes the owner named for the P4 narrowing.
OWNER_CONTROL_SCENARIOS: dict[str, str] = {
    "d05": "analysis",
    "d06": "legal_check",
    "d11": "analysis",
}


def _classification(*, task_class: str, confidence: float) -> IntentTaskResult:
    return IntentTaskResult(
        task_id="task-1",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            task_class=task_class,  # type: ignore[arg-type]
            task_class_confidence=confidence,
            requires_mcp=False,
            candidate_capabilities=("analyze",),
            confidence=0.9,
            reasoning="analysis ask over the document",
        ),
    )


def _state(task_class: str, confidence: float) -> dict[str, object]:
    return {
        "task_id": "task-1",
        "user_text": "проанализируй риски по договору",
        "thread_id": "thread-1",
        "classification": _classification(task_class=task_class, confidence=confidence),
    }


def _packet() -> ContextPacket:
    return ContextPacket(
        task_id="task-1",
        user_text="какой УНП у поставщика?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer over the fence",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            capability="attachments",
            requires_tool_call=False,
            rationale="test",
        ),
        context_summary="fence",
        untrusted_context=(
            "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
            f"{uuid4()}:Договор.docx>>>\n"
            "Поставщик: ООО «Альфа», УНП 100000111.\n"
            "<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
        ),
        answer_source="thread_attachments",
    )


def _task_input(task_class: str, confidence: float) -> ResearcherInput:
    return ResearcherInput(
        task_id="task-1",
        context_packet=_packet(),
        answer_source="thread_attachments",
        raw_user_text="какой УНП у поставщика?",
        task_class=task_class,  # type: ignore[arg-type]
        task_class_confidence=confidence,
    )


def test_the_worker_input_carries_the_class_and_its_own_confidence() -> None:
    """C2: the axis is supplied by orchestration, not re-derived by the worker."""
    state = _state("analysis", 0.93)
    snapshot = OrchestrationSnapshot.from_state(state)

    researcher_input = build_researcher_input(snapshot, state)

    assert resolved_task_class(state) == "analysis"
    assert resolved_task_class_confidence(state) == 0.93
    assert researcher_input.task_class == "analysis"
    assert researcher_input.task_class_confidence == 0.93


def test_an_unknown_or_absent_class_resolves_to_the_safe_default() -> None:
    classification = IntentTaskResult(
        task_id="task-1",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            confidence=0.9,
            reasoning="no class supplied",
        ),
    )

    assert resolved_task_class({"classification": classification}) == "general_task"
    assert resolved_task_class_confidence({"classification": classification}) == 0.0
    assert resolved_task_class({}) == "general_task"


def test_the_three_control_scenarios_are_not_strict_extraction() -> None:
    """D05 / D06 / D11 keep the model's prose: the strict filter is extraction-only."""
    for scenario, task_class in OWNER_CONTROL_SCENARIOS.items():
        assert TaskClassPolicy.is_strict_extraction(task_class, 0.95) is False, scenario


def test_the_fence_value_path_is_not_entered_by_an_analysis_turn() -> None:
    """C3: the deterministic findings answer is the *work product* of extraction.

    The ask happens to name a requisite («какой УНП…»), which used to be enough — the
    findings then replaced the whole analysis answer.
    """
    analysis = value_grounded_fence_output(_task_input("analysis", 0.95), task_id=UUID(int=1), confidence_threshold=0.5)
    legal = value_grounded_fence_output(_task_input("legal_check", 0.95), task_id=UUID(int=1), confidence_threshold=0.5)

    assert analysis is None
    assert legal is None


def test_the_fence_value_path_stays_for_a_trusted_extraction() -> None:
    extraction = value_grounded_fence_output(_task_input("extraction", 0.95), task_id=UUID(int=1), confidence_threshold=0.5)

    assert extraction is not None
    assert "100000111" in extraction.output.summary  # type: ignore[union-attr]


def test_a_low_confidence_extraction_keeps_the_safe_general_path() -> None:
    """A classifier mistake must not cost the answer: below the gate P4 does not narrow."""
    low = value_grounded_fence_output(_task_input("extraction", 0.4), task_id=UUID(int=1), confidence_threshold=0.5)

    assert low is None
