# src/palatium_ai/application/orchestration/node_inputs.py

"""Фабрики входных DTO для узлов StateGraph."""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.application.orchestration import selectors
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.analyst import AnalystInput
from palatium_ai.domain.agents.coder import CoderInput
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from palatium_ai.domain.agents.critic import CriticInput
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.researcher import (
    ATTACHMENT_REFERENCE_UNRESOLVED,
    GROUNDING_REQUIRED_EMPTY,
    ResearcherInput,
)
from palatium_ai.domain.agents.supervisor import SupervisorInput
from palatium_ai.domain.content import ProvenanceState
from palatium_ai.domain.policies.uncertainty import UncertaintyPolicy
from palatium_ai.domain.types.axes import AnswerSource

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
    from palatium_ai.application.orchestration.state import AgentGraphState
    from palatium_ai.domain.memory.profile_facts import ProfileFact


def build_supervisor_input(snapshot: OrchestrationSnapshot) -> SupervisorInput:
    """Собирает вход для Supervisor."""
    return SupervisorInput(
        task_id=snapshot.task_id,
        user_text=snapshot.user_text,
        task_kind=snapshot.task_kind,
        requires_mcp=snapshot.requires_mcp,
        candidate_capabilities=snapshot.candidate_capabilities,
        classification_confidence=snapshot.classification.confidence,
        file_reference=snapshot.file_reference,
        has_attachment_context=snapshot.has_attachment_context,
    )


def _packet_world(source: AnswerSource) -> AnswerSource:
    """The world a *packet* may claim: a bound one, or ``none`` for the default suggestion.

    ``AnswerSourcePolicy`` resolves ``knowledge_corpus`` only as a medium-confidence
    fallback (``default_knowledge`` / ``attributive_document_probe_no_edms``); every
    explicit world is HIGH. Passing the fallback through as a world made
    ``MCPCapabilityResolver`` drop EDMS from the candidate pool and bound
    ``platform.search_knowledge`` for plain document asks (P7 step 3 acceptance run).
    """
    return "none" if source == "knowledge_corpus" else source


def build_context_weaver_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
) -> ContextWeaverInput:
    """Собирает вход для ContextWeaver."""
    routing = selectors.routing_intent(state)
    return ContextWeaverInput(
        task_id=snapshot.task_id,
        user_text=snapshot.user_text,
        task_kind=snapshot.task_kind,
        route=snapshot.route,
        route_plan=snapshot.route_plan,
        requires_mcp=snapshot.requires_mcp,
        candidate_capabilities=snapshot.candidate_capabilities,
        response_shape=snapshot.response_shape,
        file_reference=snapshot.file_reference,
        # ADR-0032: only a *bound* world travels with the packet. ``knowledge_corpus`` is
        # the default suggestion (every explicit world has HIGH confidence; this one has
        # 0.5), and sending it as a world removed EDMS tools from the candidate pool —
        # live S1/S3/S4/S8/S9/S33/S34 then bound ``platform.search_knowledge`` and died.
        answer_source=_packet_world(snapshot.answer_source),
        attachment_scope=snapshot.attachment_scope,
        grounding=selectors.resolved_grounding(state),
        grounding_reason=selectors.resolved_grounding_reason(state),
        has_attachment_context=selectors.uploads_in_scope(state) and bool((state.get("untrusted_context") or "").strip()),
        has_trusted_prior=bool(routing is not None and routing.trust_prior_for_workers),
        composer_mode=state.get("composer_mode"),
        uncertainty_disposition=selectors.resolved_uncertainty_disposition(state),
        uncertainty_reason=selectors.resolved_uncertainty_reason(state),
    )


def _ask_operates_on_dialog(state: AgentGraphState) -> bool:
    """True when the Contextualizer read the ask as being about prior dialog content.

    This is the model's own semantic verdict on the *raw* ask (``refers_to_prior``), not a
    phrase list: the axis is already the routing contract, and Code never inspects words.
    """
    contextualization = state.get("contextualization")
    output = contextualization.output if contextualization is not None else None
    return bool(output is not None and output.refers_to_prior)


def build_researcher_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
) -> ResearcherInput:
    """Собирает вход для Researcher.

    When Continuity withholds trust on prior, assistant prose must not become false
    evidence for a self-contained paste-in-ask (055). Identity/prefs still arrive via
    ``memory_hints``. ``prior_context`` stays silenced by the trust axis.

    Alive continuity: do **not** erase the whole window. Dropping every turn made the
    worker invent «новый диалог» / «нет доступа к истории» while ``dialog_turns`` still
    held the thread. Keep the **user-speech spine** (roles preserved, no assistant
    answers). An ask *about the dialog itself* still gets the full transcript; if the
    window is missing entirely, ``dialog_withheld`` names that instead of inventing (I7).
    """
    from palatium_ai.domain.memory.turns import user_speech_window

    routing = selectors.routing_intent(state)
    dialog = state.get("dialog_window")
    dialog_withheld = False
    if routing is not None and not routing.trust_prior_for_workers:
        if _ask_operates_on_dialog(state):
            # The transcript is the evidence. If it is not in state at all (a protocol /
            # eval path without the pre-graph read), the turn says so instead of inventing.
            dialog_withheld = dialog is None
        else:
            dialog = user_speech_window(dialog)
    return ResearcherInput(
        task_id=snapshot.task_id,
        context_packet=snapshot.context_packet(
            state,
            fallback_strategy="reason_only",
            fallback_rationale="Researcher requires a context packet before execution.",
        ),
        prior_context=selectors.resolved_worker_prior_assistant_content(state),
        mcp_tool_output_max_chars=selectors.prompt_budget(state).mcp_tool_output_max_chars,
        revision_feedback=selectors.resolved_revision_feedback(state),
        # SB3: budgeted identity/task hints (not a dump — clip via state recall budget).
        dialog_window=dialog,
        dialog_withheld=dialog_withheld,
        memory_hints=selectors.worker_memory_hints(state),
        transformation=selectors.resolved_transformation(state),
        refers_to_prior=selectors.resolved_refers_to_prior(state),
        raw_user_text=str(state.get("user_text") or "").strip(),
        response_locale=selectors.resolved_response_locale(state),
        answer_source=selectors.resolved_answer_source(state),
        # P9 C2/C3 (SPEC-009): the class travels raw with its own confidence; the worker
        # asks ``TaskClassPolicy`` whether the label is trusted before narrowing P4.
        task_class=selectors.resolved_task_class(state),
        task_class_confidence=selectors.resolved_task_class_confidence(state),
    )


def build_coder_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
) -> CoderInput:
    """Собирает вход для Coder."""
    return CoderInput(
        task_id=snapshot.task_id,
        context_packet=snapshot.context_packet(
            state,
            fallback_strategy="code_sandbox",
            fallback_rationale="Coder requires a context packet before execution.",
        ),
        revision_feedback=selectors.resolved_revision_feedback(state),
    )


def build_analyst_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
) -> AnalystInput:
    """Собирает вход для Analyst."""
    return AnalystInput(
        task_id=snapshot.task_id,
        context_packet=snapshot.context_packet(
            state,
            fallback_strategy="data_analysis",
            fallback_rationale="Analyst requires a context packet before execution.",
        ),
        revision_feedback=selectors.resolved_revision_feedback(state),
    )


def build_critic_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
) -> CriticInput:
    """Собирает вход для Critic."""
    packet = snapshot.context_packet(
        state,
        fallback_strategy=snapshot.selected_strategy,
        fallback_rationale="Fallback packet synthesized by graph before critic execution.",
    )
    disposition = packet.uncertainty_disposition or selectors.resolved_uncertainty_disposition(state)
    unc_reason = packet.uncertainty_reason or selectors.resolved_uncertainty_reason(state)
    return CriticInput(
        task_id=snapshot.task_id,
        context_packet=packet,
        classification_confidence=snapshot.classification.confidence,
        classification_reasoning=snapshot.classification_reasoning,
        worker_summary=snapshot.worker_summary,
        selected_strategy=snapshot.selected_strategy,
        continuation_kind=selectors.resolved_continuation_kind(state),
        user_input_chars=len(selectors.resolved_user_text(state)),
        worker_confidence=selectors.resolved_worker_confidence(state),
        memory_hints=selectors.memory_hints(state),
        prior_context=selectors.resolved_prior_assistant_content(state),
        evidence_excerpts=selectors.resolved_evidence_excerpts(state),
        uncertainty_disposition=disposition,
        uncertainty_reason=unc_reason,
    )


def build_formatter_input(
    snapshot: OrchestrationSnapshot,
    state: AgentGraphState,
    *,
    profile_facts: tuple[ProfileFact, ...] = (),
) -> FormatterInput:
    """Собирает вход для Formatter (HITL только от Critic + non-suppressed Intent).

    ``profile_facts`` — детерминированное чтение профиля (SPEC-005/I8), выполненное узлом
    (единственное место, где есть порт памяти). ``turn_state`` берётся из канала состояния
    хода: если его нет, форматер не рисует блок ``ACTIVE DOCUMENT``, а не угадывает файл.
    """
    critic_result = state.get("critic")
    critic_requires_review = critic_result.requires_review if critic_result is not None else False
    intent_review = snapshot.classification.requires_review and not selectors.suppress_intent_hitl(state)
    from palatium_ai.domain.policies.worker_prose import WorkerProsePolicy

    # Unwrap a worker envelope before anything else — a prose prefix would hide the `{`.
    # Trust notices are not painted here (ADR 0022/0023, I21): they live at the document
    # boundary, so ``worker_summary`` carries the worker's prose only.
    raw_worker = snapshot.worker_summary
    worker_summary = WorkerProsePolicy.user_visible(raw_worker or "") if raw_worker else raw_worker
    execution = state.get("execution")
    policy_refusal = _is_policy_refusal_execution(execution)
    # Provenance is data, not a sentence (ADR 0022). A text prefix in ``worker_summary``
    # made the model the author of the guarantee: it could drop it, reword it, or — the
    # live defect — expand one banner line into a page of disclaimer prose the user then
    # reads as our refusal. The document boundary renders the catalog notice instead, so
    # nothing about provenance enters the model's input channel.
    #
    # A label is a measurement, not an absence of errors: ``not_applicable`` keeps the
    # banner off greeting / identity / social / refusal turns, ``unverified`` is reserved
    # for a *claimed* answer the measurement could not back.
    from palatium_ai.domain.policies.provenance import ProvenancePolicy

    tool_evidence = bool(execution is not None and getattr(execution, "tool_evidence", ()))
    execution_error = getattr(execution, "error", None)
    provenance: ProvenanceState = ProvenancePolicy.stamp(
        task_kind=str(snapshot.task_kind),
        grounding=selectors.resolved_grounding(state),
        worker_result=selectors.resolved_worker_result(state),
        grounding_degraded=bool(execution is not None and getattr(execution, "grounding_degraded", False)),
        policy_refusal=policy_refusal,
        # A successful read tool produced a payload: measured proof even when the payload
        # has no quotable prose (G12). The marker travels from the tool path, not the model.
        tool_evidence=tool_evidence,
        # Owner 2026-12-09: an answer that *is* an honest empty result or an honest tool
        # failure makes no claim about the corpus, so the "not confirmed" banner would
        # mislabel it. The code is a measured worker outcome, never read from the wording.
        honest_non_answer=ProvenancePolicy.is_honest_non_answer(execution_error),
    )

    packet = snapshot.context_packet(
        state,
        fallback_strategy="clarify" if snapshot.route == "clarification" else "format_only",
        fallback_rationale="Fallback packet synthesized by graph before formatter execution.",
    )
    disposition = packet.uncertainty_disposition or selectors.resolved_uncertainty_disposition(state)
    unc_reason = packet.uncertainty_reason or selectors.resolved_uncertainty_reason(state)
    # Leaked residual unknown → one-shot coerce (Formatter must not see raw unknown).
    coerced = UncertaintyPolicy.coerce_for_downstream(disposition, reason=unc_reason or None)
    if coerced is not None:
        disposition = UncertaintyPolicy.resolved_disposition(coerced)
        unc_reason = coerced.reason
    # Assumption basis (ADR 0023, seam 3): the reason is a free string on the wire, so it
    # is coerced to the closed ``AssumptionBasis`` *before* it can reach any renderer. An
    # unknown code yields ``None`` — the guarantee still renders, the explanation does not
    # — and increments one label-free counter; the value itself is never logged or labelled.
    assumption_basis = UncertaintyPolicy.assumption_basis(disposition, unc_reason)
    if UncertaintyPolicy.requires_assumption_mark(disposition):
        agent_metrics.record_assumption_turn()
        if not assumption_basis and unc_reason.strip():
            agent_metrics.record_assumption_basis_unknown()
    # No assumption text is glued to ``worker_summary`` (ADR 0023, I21): the boundary
    # renders the notice from ``uncertainty_disposition``, so the model's prose channel
    # stays the model's own.

    measured = selectors.resolved_worker_result(state)
    channels = selectors.formatter_memory_channels(state)
    return FormatterInput(
        task_id=snapshot.task_id,
        context_packet=packet,
        worker_summary=worker_summary,
        worker_result=measured,
        worker_missing=measured.missing if measured is not None else (),
        worker_missing_scope=measured.missing_scope if measured is not None else "coverage",
        critic_summary=snapshot.critic_summary,
        requires_review=intent_review or critic_requires_review,
        requires_user_choice=selectors.requires_user_choice(state),
        underspecification_kind=selectors.underspecification_kind(state),
        revision_feedback=selectors.resolved_revision_feedback(state),
        response_locale=selectors.resolved_response_locale(state),
        dialog_window=state.get("dialog_window"),
        # A greeting is licensed only by the turn that opens the thread: the fact is
        # computed once pre-graph (``phatic_opening``), not re-derived from the answer.
        phatic_opening=state.get("phatic_opening"),
        refers_to_prior=selectors.resolved_refers_to_prior(state),
        # Seam 3d (owner step 4): the boundary may not claim «файлы не прикреплены»
        # while the thread carries attached files (I7).
        has_thread_files=bool(state.get("has_thread_files")),
        raw_user_text=str(state.get("user_text") or "").strip(),
        # Два канала из одного прохода recall (D4b-2): пин треда — не подсказка памяти.
        memory_hints=channels.hints,
        memory_hint_kinds=channels.kinds,
        recent_notes=channels.notes,
        transformation=selectors.resolved_transformation(state),
        prior_context=selectors.resolved_prior_assistant_content(state),
        allow_worker_fallback=_allow_worker_fallback(state),
        policy_refusal=policy_refusal,
        uncertainty_disposition=disposition,
        uncertainty_reason=unc_reason,
        assumption_basis=assumption_basis,
        profile_facts=profile_facts,
        provenance=provenance,
        turn_state=state.get("turn_state"),
    )


def _is_policy_refusal_execution(execution: object | None) -> bool:
    """True when the worker already authored the final user-facing refusal copy."""
    if execution is None:
        return False
    if getattr(execution, "cannot_answer_without_source", False):
        return True
    reason = getattr(execution, "error", None)
    return isinstance(reason, str) and reason in {
        ATTACHMENT_REFERENCE_UNRESOLVED,
        GROUNDING_REQUIRED_EMPTY,
    }


def _allow_worker_fallback(state: AgentGraphState) -> bool:
    """Whether the Formatter may paint the worker draft before its first token.

    The fallback is a legacy TTFT bridge; under an active single-writer contract with
    the Formatter as owner it would be replaced by the Formatter answer (055). When
    the axis is off (``mode_formatter``) or this thread is outside the rollout, the
    legacy behaviour stays.
    """
    reason = state.get("presentation_owner_reason")
    if reason in (None, "mode_formatter", "rollout_excluded"):
        return True
    return state.get("presentation_owner") != "formatter"
