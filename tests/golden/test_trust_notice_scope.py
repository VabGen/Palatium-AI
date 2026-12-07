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
