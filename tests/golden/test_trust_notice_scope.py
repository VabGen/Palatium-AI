# tests/golden/test_trust_notice_scope.py

"""Golden (R2.1): the trust banner follows the measurement, not the absence of errors.

Two turns reach the same boundary with the same degraded worker:

* a greeting / identity / social turn never had a source to check — it must arrive as
  ``not_applicable`` and paint **no** notice; labelling it ``unverified`` was the live
  defect (a disclaimer over «Здравствуйте!»);
* a required-grounding turn that answered without support keeps the notice and is
  stamped ``unverified``, because that is exactly what the check measures.

The harness is the real ``build_formatter_input`` + ``align_formatter_meta``; no model
runs and no prompt is involved.
"""

from __future__ import annotations

from typing import Any

from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import ResearcherOutput, ResearcherTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent


def _execution() -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="partial",
        confidence=0.4,
        output=ResearcherOutput(
            summary="Ответ без источника.",
            confidence=0.4,
            grounding_degraded=True,
        ),
        grounding_degraded=True,
    )


def _state(*, task_kind: str, grounding: str) -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет" if task_kind == "social_conversation" else "какие условия оплаты?",
        "response_locale": "ru-RU",
        "routing_intent": EffectiveRoutingIntent(
            task_kind=task_kind,  # type: ignore[arg-type]
            requires_mcp=False,
            grounding=grounding,  # type: ignore[arg-type]
            grounding_reason="measured",
            reasoning="golden",
        ),
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind=task_kind,  # type: ignore[arg-type]
                requires_mcp=False,
                candidate_capabilities=(),
                confidence=0.9,
                reasoning="golden",
            ),
        ),
        "execution": _execution(),
    }


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Ответ."),),
        meta=DocumentMeta(confidence=0.8),
    )


def _aligned(*, task_kind: str, grounding: str) -> ContentDocument:
    state = _state(task_kind=task_kind, grounding=grounding)
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]
    return align_formatter_meta(_document(), task_input)


def test_a_social_turn_carries_no_notice_and_no_unverified_label() -> None:
    aligned = _aligned(task_kind="social_conversation", grounding="none")

    assert aligned.meta.provenance == "not_applicable"
    assert [block.type for block in aligned.blocks] == ["paragraph"]


def test_a_required_grounding_turn_without_support_keeps_the_notice() -> None:
    aligned = _aligned(task_kind="knowledge_request", grounding="required")

    assert aligned.meta.provenance == "unverified"
    assert aligned.blocks[0].type == "callout"


# ── owner 2026-12-09: the banner is scoped to required grounding without proof ──


def _non_answer_execution(error: str) -> ResearcherTaskResult:
    """The worker *is* reporting a measured empty result or a tool failure."""
    return ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="partial",
        confidence=0.0,
        output=ResearcherOutput(summary="В СЭД ничего не найдено.", confidence=0.0),
        error=error,
    )


def _non_answer_document(*, task_kind: str, grounding: str, error: str) -> ContentDocument:
    state = _state(task_kind=task_kind, grounding=grounding)
    state["execution"] = _non_answer_execution(error)
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]
    return align_formatter_meta(_document(), task_input)


def test_an_honest_empty_result_carries_no_notice() -> None:
    from palatium_ai.domain.agents.researcher import MCP_EMPTY_RESULT

    aligned = _non_answer_document(task_kind="knowledge_request", grounding="required", error=MCP_EMPTY_RESULT)

    assert aligned.meta.provenance == "not_applicable"
    assert [block.type for block in aligned.blocks] == ["paragraph"]


def test_an_honest_tool_failure_carries_no_notice() -> None:
    from palatium_ai.domain.agents.researcher import MCP_SERVER_UNAVAILABLE

    aligned = _non_answer_document(task_kind="knowledge_request", grounding="required", error=MCP_SERVER_UNAVAILABLE)

    assert aligned.meta.provenance == "not_applicable"
    assert [block.type for block in aligned.blocks] == ["paragraph"]


def test_a_claim_without_support_still_keeps_the_notice() -> None:
    from palatium_ai.domain.agents.researcher import GROUNDING_REQUIRED_NO_EVIDENCE

    aligned = _non_answer_document(task_kind="knowledge_request", grounding="required", error=GROUNDING_REQUIRED_NO_EVIDENCE)

    assert aligned.meta.provenance == "unverified"
    assert aligned.blocks[0].type == "callout"


def test_an_optional_grounding_turn_without_support_carries_no_notice() -> None:
    """A general answer was not failed by a check it never had to pass.

    The worker *did* measure (a record exists) and produced no finding: with grounding
    ``optional`` that is not a broken promise, so the banner stays off.
    """
    from palatium_ai.domain.agents.evidence import Coverage, WorkerResult

    state = _state(task_kind="knowledge_request", grounding="optional")
    measured = WorkerResult(
        status="no_evidence",
        findings=(),
        missing=("evidence_quotes_not_verbatim",),
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=0,
            units_read=0,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    state["execution"] = ResearcherTaskResult(
        task_id="task-1",
        agent_role="researcher",
        status="partial",
        confidence=0.4,
        output=ResearcherOutput(
            summary="Ответ общими словами, без цитаты.",
            confidence=0.4,
            measured=measured,
        ),
        worker_result=measured,
    )
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state)  # type: ignore[arg-type]
    aligned = align_formatter_meta(_document(), task_input)

    assert aligned.meta.provenance == "not_applicable"
    assert [block.type for block in aligned.blocks] == ["paragraph"]
