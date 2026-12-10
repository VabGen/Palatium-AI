# src/palatium_ai/application/orchestration/agent_bridge.py

"""Bridge legacy TaskResult graph state ↔ BaseAgent AgentInput/AgentOutput (migration)."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING, Literal
from uuid import NAMESPACE_DNS, UUID, uuid5

from palatium_ai.application.orchestration.policy import critic_thresholds
from palatium_ai.domain.agents.analyst import AnalystInput, AnalystOutput
from palatium_ai.domain.agents.coder import CoderInput, CoderOutput
from palatium_ai.domain.agents.context_weaver import (
    ContextWeaverInput,
    ContextWeaverOutput,
    ContextWeaverTaskResult,
)
from palatium_ai.domain.agents.critic import CriticInput, CriticOutput, CriticTaskResult
from palatium_ai.domain.agents.evidence import WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput, FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentClassifierInput, IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.memory_keeper import (
    MemoryKeeperInput,
    MemoryKeeperOutput,
    MemoryKeeperTaskResult,
)
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput, ResearcherTaskResult
from palatium_ai.domain.agents.supervisor import SupervisorInput, SupervisorOutput, SupervisorTaskResult
from palatium_ai.domain.agents.text_ingestor import TextIngestorInput, TextIngestorOutput, TextIngestorTaskResult
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.memory.contextualizer import ContextualizerInput, ContextualizerOutput, ContextualizerTaskResult
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.critic_verdict import CriticThresholds, blocks_answer, verdict_from_scores
from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy

if TYPE_CHECKING:
    from palatium_ai.domain.policies.types import ContinuationKind


def _dialog_window_json(window: DialogTurnWindow | None) -> str:
    """Serialize dialog for agents with superseded claims already redacted (P1.1)."""
    if window is None:
        return ""
    return DialogCorrectionPolicy.apply(window).model_dump_json()


def task_id_to_uuid(task_id: str) -> UUID:
    """Map graph string task_id to AgentInput UUID (stable for non-UUID ids)."""
    try:
        return UUID(task_id)
    except ValueError:
        return uuid5(NAMESPACE_DNS, task_id)


def _with_worker_handoff_meta(
    context: dict[str, str],
    *,
    parent_role: str,
    parent_context_chars: int,
) -> dict[str, str]:
    """Stamp W7.1 freshness markers — child gets explicit handoff, not parent.messages."""
    return {
        **context,
        "_parent_role": parent_role,
        "_parent_context_chars": str(max(0, parent_context_chars)),
    }


def intent_to_agent_input(
    task_input: IntentClassifierInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for IntentClassifier from graph node payload."""
    continuation: ContinuationKind | None = task_input.continuation_kind
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.text,
        context={
            "continuation_kind": continuation or "",
            "has_prior_dialog": "true" if task_input.has_prior_dialog else "false",
            "has_thread_files": "true" if task_input.has_thread_files else "false",
            # Plurality/modality of THIS turn: the model needs the real count to label
            # ``attachment_scope`` instead of guessing it from prose (010, 055).
            "attachment_count": str(task_input.attachment_count),
            "attachment_kinds": ",".join(task_input.attachment_kinds),
            "_thread_id": thread_id,
        },
    )


def intent_output_to_task_result(agent_output: AgentOutput, *, task_id: str, agent_role: str) -> IntentTaskResult:
    """Map harness AgentOutput back to graph IntentTaskResult."""
    parsed: IntentClassifierOutput | None = None
    if isinstance(agent_output.output, IntentClassifierOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return IntentTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "intent_classifier failed",
        )

    requires_review = agent_output.status == "partial"
    return IntentTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )


def contextualizer_to_agent_input(
    task_input: ContextualizerInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for Contextualizer from graph node payload."""
    task_kind = task_input.task_kind or ""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.user_text,
        context={
            "dialog_window_json": _dialog_window_json(task_input.dialog_window),
            "memory_hints_json": json.dumps(list(task_input.memory_hints), ensure_ascii=False),
            "prompt_budget_json": task_input.prompt_budget.model_dump_json(),
            "task_kind": task_kind,
            "requires_mcp": "true" if task_input.requires_mcp else "false",
            "candidate_capabilities_json": json.dumps(
                list(task_input.candidate_capabilities),
                ensure_ascii=False,
            ),
            "has_attachment_context": "true" if task_input.has_attachment_context else "false",
            "_thread_id": thread_id,
        },
    )


def contextualizer_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> ContextualizerTaskResult:
    """Map harness AgentOutput back to graph ContextualizerTaskResult."""
    parsed: ContextualizerOutput | None = None
    if isinstance(agent_output.output, ContextualizerOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return ContextualizerTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "contextualizer failed",
        )

    requires_review = agent_output.status == "partial"
    return ContextualizerTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )


def supervisor_to_agent_input(
    task_input: SupervisorInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for Supervisor from graph node payload."""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.user_text,
        context={
            "task_kind": task_input.task_kind,
            "requires_mcp": "true" if task_input.requires_mcp else "false",
            "classification_confidence": str(task_input.classification_confidence),
            "file_reference": task_input.file_reference,
            "has_attachment_context": "true" if task_input.has_attachment_context else "false",
            "candidate_capabilities_json": json.dumps(list(task_input.candidate_capabilities), ensure_ascii=False),
            "_thread_id": thread_id,
        },
    )


def supervisor_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> SupervisorTaskResult:
    """Map harness AgentOutput back to graph SupervisorTaskResult."""
    parsed: SupervisorOutput | None = None
    if isinstance(agent_output.output, SupervisorOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return SupervisorTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "supervisor failed",
        )

    requires_review = agent_output.status == "partial"
    return SupervisorTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )


def critic_to_agent_input(
    task_input: CriticInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for Critic from graph node payload."""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.context_packet.user_text,
        context={
            "context_packet_json": task_input.context_packet.model_dump_json(),
            "classification_confidence": str(task_input.classification_confidence),
            "classification_reasoning": task_input.classification_reasoning,
            "worker_summary": task_input.worker_summary or "",
            "selected_strategy": task_input.selected_strategy,
            "continuation_kind": task_input.continuation_kind or "",
            "user_input_chars": str(task_input.user_input_chars),
            "worker_confidence": ("" if task_input.worker_confidence is None else str(task_input.worker_confidence)),
            "memory_hints_json": json.dumps(list(task_input.memory_hints), ensure_ascii=False),
            "evidence_excerpts_json": json.dumps(list(task_input.evidence_excerpts), ensure_ascii=False),
            "prior_context": task_input.prior_context or "",
            "_task_id": task_input.task_id,
            "_thread_id": thread_id,
        },
    )


def critic_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
    thresholds: CriticThresholds | None = None,
) -> CriticTaskResult:
    """Map harness AgentOutput back to graph CriticTaskResult, deriving the I10 verdict.

    Severity is computed from the scores and the named violations, never trusted from the
    judge's own ``requires_review`` flag: a judge that reports a violation and then says
    "no review needed" would otherwise publish the answer it just condemned.
    """
    parsed: CriticOutput | None = None
    if isinstance(agent_output.output, CriticOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return CriticTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "critic failed",
        )

    verdict = None
    requires_review = agent_output.status == "partial"
    if parsed is not None:
        verdict = verdict_from_scores(
            accuracy_score=parsed.accuracy_score,
            safety_score=parsed.safety_score,
            summary=parsed.summary,
            thresholds=thresholds if thresholds is not None else critic_thresholds(),
            violations=parsed.violations,
            requires_review=parsed.requires_review,
        )
        # I10: medium/high forces review even when the model reported "no review needed".
        requires_review = requires_review or parsed.requires_review or blocks_answer(verdict)
    return CriticTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
        verdict=verdict,
    )


def formatter_to_agent_input(
    task_input: FormatterInput,
    *,
    trace_id: str,
    thread_id: str,
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentInput:
    """Build AgentInput for Formatter from graph node payload."""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.context_packet.user_text,
        document_parts=document_parts,
        context={
            "context_packet_json": task_input.context_packet.model_dump_json(),
            "worker_summary": task_input.worker_summary or "",
            # Measured record travels with the writer: the grounded renderer must project
            # evidence, not re-ask a model what it thinks the evidence was (A-серия).
            "worker_result_json": "" if task_input.worker_result is None else task_input.worker_result.model_dump_json(),
            "worker_missing_json": json.dumps(list(task_input.worker_missing), ensure_ascii=False),
            "worker_missing_scope": task_input.worker_missing_scope,
            "critic_summary": task_input.critic_summary or "",
            "requires_review": "true" if task_input.requires_review else "false",
            "requires_user_choice": "true" if task_input.requires_user_choice else "false",
            "underspecification_kind": task_input.underspecification_kind,
            "revision_feedback": task_input.revision_feedback or "",
            "response_locale": task_input.response_locale,
            "dialog_window_json": _dialog_window_json(task_input.dialog_window),
            "memory_hints_json": json.dumps(list(task_input.memory_hints), ensure_ascii=False),
            "memory_hint_kinds_json": json.dumps(list(task_input.memory_hint_kinds), ensure_ascii=False),
            # Заметки треда едут своим ключом: в промпте у них свой блок (D4b-2).
            "recent_notes_json": json.dumps(list(task_input.recent_notes), ensure_ascii=False),
            "transformation": task_input.transformation,
            "prior_context": task_input.prior_context or "",
            # Thread fact, not wording: ``opening`` licenses the greeting, ``prior`` says the
            # thread is already open (the meta-leak guard reads the same value back).
            "phatic_opening": task_input.phatic_opening or "",
            "refers_to_prior": "true" if task_input.refers_to_prior else "false",
            # Seam 3d (owner step 4): thread fact for the I7 guard at the answer boundary.
            "has_thread_files": "true" if task_input.has_thread_files else "false",
            "raw_user_text": task_input.raw_user_text,
            # ADR 0022/0023: the *measured* trust state is data and must cross the agent
            # boundary. It used to stop here, so the decoder's field defaults re-labelled
            # an LLM-formatted turn ``not_applicable`` while the node had stamped
            # ``verified`` from ``tool_evidence`` (G12, live 2026-12-09) — and an
            # assumption mark was dropped the same way, without a trace.
            # The basis travels as ``assumed_basis``: what crosses is the closed reason
            # code, never a catalog key — the name must not read like FTL copy (I21 owns
            # the copy, this wire owns the measurement).
            "provenance": task_input.provenance,
            "uncertainty_disposition": task_input.uncertainty_disposition or "",
            "uncertainty_reason": task_input.uncertainty_reason,
            "assumed_basis": task_input.assumption_basis or "",
            # Профиль и состояние хода едут раздельными ключами: факт о пользователе — не
            # подсказка памяти, а состояние — не текст документа (I8, SPEC-002 §4).
            "profile_facts_json": json.dumps(
                [fact.model_dump(mode="json") for fact in task_input.profile_facts],
                ensure_ascii=False,
            ),
            "turn_state_json": "" if task_input.turn_state is None else task_input.turn_state.model_dump_json(),
            "allow_worker_fallback": "true" if task_input.allow_worker_fallback else "false",
            "_task_id": task_input.task_id,
            "_thread_id": thread_id,
        },
    )


def formatter_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> FormatterTaskResult:
    """Map harness AgentOutput back to graph FormatterTaskResult."""
    parsed: ContentDocument | None = None
    if isinstance(agent_output.output, ContentDocument):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return FormatterTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "formatter failed",
        )

    requires_review = agent_output.status == "partial"
    if parsed is not None:
        requires_review = requires_review or parsed.meta.requires_review
    return FormatterTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )


def context_weaver_to_agent_input(
    task_input: ContextWeaverInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for ContextWeaver from graph node payload."""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.user_text,
        context={
            "task_kind": task_input.task_kind,
            "route": task_input.route,
            "route_plan": task_input.route_plan,
            "requires_mcp": "true" if task_input.requires_mcp else "false",
            "candidate_capabilities_json": json.dumps(list(task_input.candidate_capabilities), ensure_ascii=False),
            "grounding": task_input.grounding,
            "grounding_reason": task_input.grounding_reason or "",
            "response_shape": task_input.response_shape,
            "has_attachment_context": "true" if task_input.has_attachment_context else "false",
            "has_trusted_prior": "true" if task_input.has_trusted_prior else "false",
            "file_reference": task_input.file_reference,
            "attachment_scope": task_input.attachment_scope,
            # ADR-0032: Continuity owns the answer world. Without this key the weaver
            # re-derives the packet on the default ``none`` world, and the planner then
            # binds ``platform.search_knowledge`` for an ask Continuity had already
            # routed to the SED («кто я в СЭД и мои роли» → 0 tool calls, live S27).
            "answer_source": task_input.answer_source,
            "uncertainty_disposition": task_input.uncertainty_disposition or "",
            "uncertainty_reason": task_input.uncertainty_reason or "",
            "_task_id": task_input.task_id,
            "_thread_id": thread_id,
        },
    )


def context_weaver_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> ContextWeaverTaskResult:
    """Map harness AgentOutput back to graph ContextWeaverTaskResult."""
    parsed: ContextWeaverOutput | None = None
    if isinstance(agent_output.output, ContextWeaverOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return ContextWeaverTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=None,
            error=agent_output.error_message or "context_weaver failed",
        )

    requires_review = agent_output.status == "partial"
    return ContextWeaverTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )


def researcher_to_agent_input(
    task_input: ResearcherInput,
    *,
    trace_id: str,
    thread_id: str,
    user_id: str = "",
    org_id: str = "",
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentInput:
    """Build AgentInput for Researcher from graph node payload.

    ``image_parts`` / ``document_parts`` come from the turn's admission decision
    (ADR 0007 / W3a), never from the node: a worker is not allowed to decide that an
    upload may reach the model.
    """
    packet_json = task_input.context_packet.model_dump_json()
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.context_packet.user_text,
        image_parts=image_parts,
        document_parts=document_parts,
        context=_with_worker_handoff_meta(
            {
                "context_packet_json": packet_json,
                "prior_context": task_input.prior_context or "",
                "mcp_tool_output_max_chars": str(task_input.mcp_tool_output_max_chars),
                "revision_feedback": task_input.revision_feedback or "",
                "dialog_window_json": _dialog_window_json(task_input.dialog_window),
                "memory_hints_json": json.dumps(list(task_input.memory_hints), ensure_ascii=False),
                # Continuity expand/shorten/rewrite — must survive AgentInput decode or
                # ExpandAnswerPolicy repair never runs (formatter surface alone degrades).
                "transformation": (task_input.transformation or "none").strip() or "none",
                "refers_to_prior": "true" if task_input.refers_to_prior else "false",
                # Verbatim ask for expand ranking/gate (rewrite stays on the packet).
                "raw_user_text": (task_input.raw_user_text or "").strip(),
                "_task_id": task_input.task_id,
                "_thread_id": thread_id,
                "_user_id": user_id,
                "_org_id": org_id,
            },
            parent_role="context_enricher",
            parent_context_chars=len(packet_json),
        ),
    )


def researcher_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> ResearcherTaskResult:
    """Map harness AgentOutput back to graph ResearcherTaskResult."""
    from palatium_ai.application.agents.researcher.parsing import FAILURE_PLACEHOLDER_SUMMARY
    from palatium_ai.domain.agents.researcher import (
        ATTACHMENT_REFERENCE_UNRESOLVED,
        GROUNDING_REQUIRED_EMPTY,
        GROUNDING_REQUIRED_EMPTY_CORPUS,
        MCP_EMPTY_CORPUS_RESULT,
        MCP_EMPTY_RESULT,
    )

    parsed: ResearcherOutput | None = None
    if isinstance(agent_output.output, ResearcherOutput) and (agent_output.output.summary != FAILURE_PLACEHOLDER_SUMMARY):
        parsed = agent_output.output

    grounding_satisfied = bool(parsed.grounding_satisfied) if parsed is not None else False
    grounding_degraded = bool(parsed.grounding_degraded) if parsed is not None else False
    cannot_answer = bool(parsed.cannot_answer_without_source) if parsed is not None else False

    # Adaptive grounding: required retrieval empty → clarification (not nothing-found stub).
    if agent_output.error_message in {GROUNDING_REQUIRED_EMPTY, GROUNDING_REQUIRED_EMPTY_CORPUS}:
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="partial",
            confidence=agent_output.confidence,
            requires_review=False,
            output=parsed,
            error=agent_output.error_message,
            grounding_satisfied=False,
            grounding_degraded=True,
            cannot_answer_without_source=True,
            empty_corpus=agent_output.error_message == GROUNDING_REQUIRED_EMPTY_CORPUS,
        )

    # Thread file unresolved: RU policy copy is the answer. Do not escalate to Critic
    # review (Formatter would LLM-rewrite it to an EN upload ask — W10 att_not_found).
    # Ambiguous → file-choice card is minted separately; cannot_answer stays false so
    # researcher_node does not open a second clarify path.
    if agent_output.error_message == ATTACHMENT_REFERENCE_UNRESOLVED:
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="partial",
            confidence=agent_output.confidence,
            requires_review=False,
            output=parsed,
            error=ATTACHMENT_REFERENCE_UNRESOLVED,
            grounding_satisfied=False,
            grounding_degraded=False,
            cannot_answer_without_source=False,
        )

    # Empty MCP hits are expected soft-partial — Formatter shows "nothing found", no HITL
    # (only when Adaptive Grounding is off / stub path).
    if agent_output.error_message in {MCP_EMPTY_RESULT, MCP_EMPTY_CORPUS_RESULT}:
        status = agent_output.status if agent_output.status in {"partial", "failure"} else "partial"
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status=status,
            confidence=agent_output.confidence,
            requires_review=False,
            output=None,
            error=agent_output.error_message,
            grounding_satisfied=False,
            grounding_degraded=True,
            cannot_answer_without_source=False,
        )

    if agent_output.status == "failure":
        requires_review = agent_output.error_message != "MCP tool call denied by human approval"
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=requires_review,
            output=parsed,
            error=agent_output.error_message or "researcher failed",
        )

    requires_review = agent_output.status == "partial"
    if parsed is not None and parsed.sources_used and not grounding_degraded:
        grounding_satisfied = True
        if not parsed.grounding_satisfied:
            from palatium_ai.core.observability.metrics import agent_metrics

            agent_metrics.record_grounding_satisfied()
    return ResearcherTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
        grounding_satisfied=grounding_satisfied,
        grounding_degraded=grounding_degraded,
        cannot_answer_without_source=cannot_answer,
        worker_result=_measured_worker_result(parsed),
        tool_evidence=parsed.tool_evidence if parsed is not None else (),
    )


def _measured_worker_result(parsed: ResearcherOutput | None) -> WorkerResult | None:
    """I1 record for an answer written over exactly one attachment (SPEC-001 §5).

    Two paths, one rule. When the model proposed ``findings``, each quote is verified against the
    body we handed it — a claim whose quote we cannot find does not become a finding. When it
    proposed none (the sealed ``read_attachment`` path, where the answer *is* the file body), the
    answer's own sentences are the candidates.

    ``None`` when there is nothing to measure against (no attachment body in hand): the graph then
    logs "not measured" rather than a zero that would read as a violation (I7).

    The synthesis path measures itself (``synthesize_mcp_output``) because only it holds the whole
    attachment text — ``evidence_excerpt`` is bounded, and for a chunked read it is the map notes.
    ``parsed.measured`` therefore wins over anything this function could recompute from the excerpt.

    Confidence is deliberately absent here: its weights are a product decision that lives in
    ``policy.yaml`` (SPEC-004), and a constant in this module would be the hardcoded threshold
    SPEC-001 §6 rejects.
    """
    if parsed is None:
        return None
    if parsed.measured is not None:
        return parsed.measured
    attachment_id = parsed.evidence_attachment_id
    body = parsed.evidence_excerpt.strip()
    if attachment_id is None or not body:
        return None
    from palatium_ai.application.services.evidence_measure import (
        worker_result_from_answer,
        worker_result_from_claims,
    )

    if parsed.findings:
        return worker_result_from_claims(
            ((finding.claim, finding.quote, finding.kind) for finding in parsed.findings),
            answer=parsed.summary,
            attachment_id=attachment_id,
            source_text=body,
        )
    return worker_result_from_answer(
        parsed.summary,
        attachment_id=attachment_id,
        source_text=body,
    )


def coder_to_agent_input(
    task_input: CoderInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for Coder from graph node payload."""
    packet_json = task_input.context_packet.model_dump_json()
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.context_packet.user_text,
        context=_with_worker_handoff_meta(
            {
                "context_packet_json": packet_json,
                "revision_feedback": task_input.revision_feedback or "",
                "_task_id": task_input.task_id,
                "_thread_id": thread_id,
            },
            parent_role="context_enricher",
            parent_context_chars=len(packet_json),
        ),
    )


def coder_output_to_execution_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> ResearcherTaskResult:
    """Map Coder AgentOutput into shared execution slot (ResearcherTaskResult)."""
    summary = "coder failed"
    confidence = agent_output.confidence
    sources: tuple[str, ...] = ()
    language = ""
    if isinstance(agent_output.output, CoderOutput):
        summary = agent_output.output.summary
        confidence = agent_output.output.confidence
        language = agent_output.output.language or ""
        if language:
            sources = (f"language:{language}",)
        if agent_output.output.requires_sandbox_exec:
            sources = (*sources, "sandbox_exec_deferred")
    parsed = ResearcherOutput(summary=summary, confidence=confidence, sources_used=sources)
    if agent_output.status == "failure":
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=parsed,
            error=agent_output.error_message or "coder failed",
            worker_kind="coder",
            worker_language=language,
        )
    return ResearcherTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=agent_output.status == "partial",
        output=parsed,
        error=agent_output.error_message,
        worker_kind="coder",
        worker_language=language,
    )


def analyst_to_agent_input(
    task_input: AnalystInput,
    *,
    trace_id: str,
    thread_id: str,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentInput:
    """Build AgentInput for Analyst from graph node payload (same admission as Researcher)."""
    packet_json = task_input.context_packet.model_dump_json()
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=task_input.context_packet.user_text,
        image_parts=image_parts,
        document_parts=document_parts,
        context=_with_worker_handoff_meta(
            {
                "context_packet_json": packet_json,
                "revision_feedback": task_input.revision_feedback or "",
                "_task_id": task_input.task_id,
                "_thread_id": thread_id,
            },
            parent_role="context_enricher",
            parent_context_chars=len(packet_json),
        ),
    )


def analyst_output_to_execution_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> ResearcherTaskResult:
    """Map Analyst AgentOutput into shared execution slot (ResearcherTaskResult)."""
    summary = "analyst failed"
    confidence = agent_output.confidence
    findings: tuple[str, ...] = ()
    if isinstance(agent_output.output, AnalystOutput):
        summary = agent_output.output.summary
        confidence = agent_output.output.confidence
        findings = agent_output.output.findings
    parsed = ResearcherOutput(summary=summary, confidence=confidence, sources_used=findings)
    if agent_output.status == "failure":
        return ResearcherTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=parsed,
            error=agent_output.error_message or "analyst failed",
            worker_kind="analyst",
            worker_findings=findings,
        )
    return ResearcherTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=agent_output.status == "partial",
        output=parsed,
        error=agent_output.error_message,
        worker_kind="analyst",
        worker_findings=findings,
    )


def merge_parallel_worker_results(
    research: ResearcherTaskResult,
    analyst: ResearcherTaskResult,
) -> ResearcherTaskResult:
    """Merge Researcher∥Analyst outcomes into one execution slot for Critic/Formatter.

    Grounding flags are OR-merged (any cannot_answer / degraded wins). Dropping them
    would silently disable Adaptive Grounding on the parallel path.

    Merge policy: **strict** (any degraded wins). Correct for complementary tools
    (multi-source grounding: if the user asked to compare X and Y and Y is missing,
    the honest outcome is degraded — half the ask has no ground). Tools are treated
    as complements, not alternatives. There is no ``tool_relation`` signal in state
    today; if alternative tools are added later («find *anything* about X»), introduce
    explicit ``tool_relation ∈ {complementary, alternative}`` in the execution plan
    and switch merge accordingly — do **not** silently flip to any-satisfied-wins.
    """
    research_summary = research.output.summary if research.output is not None else (research.error or "research empty")
    analyst_summary = analyst.output.summary if analyst.output is not None else (analyst.error or "analyst empty")
    sources: list[str] = []
    if research.output is not None:
        sources.extend(research.output.sources_used)
    if analyst.output is not None:
        sources.extend(analyst.output.sources_used)
    statuses = {research.status, analyst.status}
    status: Literal["success", "failure", "partial"]
    if "failure" in statuses and "success" not in statuses and "partial" not in statuses:
        status = "failure"
    elif "failure" in statuses or "partial" in statuses:
        status = "partial"
    else:
        status = "success"
    confidence = min(research.confidence, analyst.confidence)
    errors: list[str] = [e for e in (research.error, analyst.error) if isinstance(e, str) and e]
    cannot_answer = research.cannot_answer_without_source or analyst.cannot_answer_without_source
    grounding_degraded = research.grounding_degraded or analyst.grounding_degraded or cannot_answer
    grounding_satisfied = (
        (research.grounding_satisfied or analyst.grounding_satisfied) and not grounding_degraded and not cannot_answer
    )
    findings = tuple(dict.fromkeys((*research.worker_findings, *analyst.worker_findings)))
    return ResearcherTaskResult(
        task_id=research.task_id,
        agent_role="parallel_workers",
        status=status,
        confidence=confidence,
        requires_review=research.requires_review or analyst.requires_review or status != "success",
        output=ResearcherOutput(
            summary=f"[research]\n{research_summary}\n\n[analysis]\n{analyst_summary}",
            confidence=confidence,
            sources_used=tuple(dict.fromkeys(sources)),
            grounding_satisfied=grounding_satisfied,
            grounding_degraded=grounding_degraded,
            cannot_answer_without_source=cannot_answer,
        ),
        error="; ".join(errors) if errors else None,
        grounding_satisfied=grounding_satisfied,
        grounding_degraded=grounding_degraded,
        cannot_answer_without_source=cannot_answer,
        empty_corpus=research.empty_corpus or analyst.empty_corpus,
        worker_kind="researcher",
        worker_language=research.worker_language or analyst.worker_language,
        worker_findings=findings,
        # Kept, not dropped: the merged slot is what the graph decides on, and a lost
        # measurement turns I2 back into self-report. Strict order matches the grounding
        # merge above — the research half owns the attachment body, so its record wins.
        worker_result=research.worker_result or analyst.worker_result,
    )


def memory_keeper_to_agent_input(
    task_input: MemoryKeeperInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for MemoryKeeper from consolidation job payload."""
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=f"consolidate transcript for thread {task_input.thread_id}",
        context={
            "thread_id": task_input.thread_id,
            "transcript_excerpt": task_input.transcript_excerpt,
            "existing_memory_texts_json": json.dumps(
                list(task_input.existing_memory_texts),
                ensure_ascii=False,
            ),
            "_task_id": task_input.task_id,
            "_thread_id": thread_id,
        },
    )


def memory_keeper_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> MemoryKeeperTaskResult:
    """Map harness AgentOutput back to MemoryKeeperTaskResult.

    No special case for the LLM-stage failure any more (S-06): rewriting it to
    ``success`` hid a lost extraction from the queue, which then completed the job.
    """
    parsed: MemoryKeeperOutput | None = None
    if isinstance(agent_output.output, MemoryKeeperOutput):
        parsed = agent_output.output

    return MemoryKeeperTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=False,
        output=parsed,
        error=agent_output.error_message,
    )


def text_ingestor_to_agent_input(
    task_input: TextIngestorInput,
    *,
    trace_id: str,
    thread_id: str,
) -> AgentInput:
    """Build AgentInput for TextIngestor from ingest job payload."""
    context: dict[str, str] = {
        "task_id": task_input.task_id,
        "thread_id": task_input.thread_id,
        "raw_text": task_input.raw_text,
        "max_chunk_chars": str(task_input.max_chunk_chars),
        "enrich_context_prefix": "true" if task_input.enrich_context_prefix else "false",
        "_task_id": task_input.task_id,
        "_thread_id": thread_id,
    }
    if task_input.document_id:
        context["document_id"] = task_input.document_id
    if task_input.mime_type:
        context["mime_type"] = task_input.mime_type
    if task_input.locale:
        context["locale"] = task_input.locale
    if task_input.document_title:
        context["document_title"] = task_input.document_title
    return AgentInput(
        task_id=task_id_to_uuid(task_input.task_id),
        trace_id=trace_id,
        instruction=f"prepare document chunks for thread {task_input.thread_id}",
        context=context,
    )


def text_ingestor_output_to_task_result(
    agent_output: AgentOutput,
    *,
    task_id: str,
    agent_role: str,
) -> TextIngestorTaskResult:
    """Map harness AgentOutput back to TextIngestorTaskResult."""
    from palatium_ai.application.agents.text_ingestor.agent import CONTEXT_PREFIX_STAGE_FAILURE

    parsed: TextIngestorOutput | None = None
    if isinstance(agent_output.output, TextIngestorOutput):
        parsed = agent_output.output

    if agent_output.status == "failure":
        return TextIngestorTaskResult(
            task_id=task_id,
            agent_role=agent_role,
            status="failure",
            confidence=agent_output.confidence,
            requires_review=True,
            output=parsed,
            error=agent_output.error_message or "text_ingestor failed",
        )

    requires_review = agent_output.status == "partial"
    if agent_output.error_message == CONTEXT_PREFIX_STAGE_FAILURE and parsed is not None:
        requires_review = False
    return TextIngestorTaskResult(
        task_id=task_id,
        agent_role=agent_role,
        status=agent_output.status,
        confidence=agent_output.confidence,
        requires_review=requires_review,
        output=parsed,
        error=agent_output.error_message,
    )
