# src/palatium_ai/application/orchestration/nodes.py

"""LangGraph node bodies — delegate agent execution to Harness (065)."""

from __future__ import annotations

import asyncio
import contextlib

from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Literal, cast

from langgraph.graph import END

from palatium_ai.application.orchestration import node_inputs, selectors
from palatium_ai.application.orchestration.agent_bridge import (
    analyst_output_to_execution_result,
    analyst_to_agent_input,
    coder_output_to_execution_result,
    coder_to_agent_input,
    context_weaver_output_to_task_result,
    context_weaver_to_agent_input,
    contextualizer_output_to_task_result,
    contextualizer_to_agent_input,
    critic_output_to_task_result,
    critic_to_agent_input,
    formatter_output_to_task_result,
    formatter_to_agent_input,
    intent_output_to_task_result,
    intent_to_agent_input,
    merge_parallel_worker_results,
    researcher_output_to_task_result,
    researcher_to_agent_input,
    supervisor_output_to_task_result,
    supervisor_to_agent_input,
)
from palatium_ai.application.orchestration.node_runtime import run_logged_node
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.orchestration.writer import current_owner, decide_and_record
from palatium_ai.application.services.attachment_prepare import AttachmentPrepareOutcome
from palatium_ai.application.services.intent_hitl_flow import max_quality_revisions
from palatium_ai.application.services.intent_retry_gate import current_intent_retry_gate, narrowest_bound_latency_ms
from palatium_ai.application.services.memory_recall import load_profile, recall_for_thread
from palatium_ai.application.services.routing_intent_resolver import resolve_routing_intent
from palatium_ai.application.services.turn_attachment_context import get_turn_attachment_context
from palatium_ai.application.services.turn_budget_guard import current_turn_budget_slot
from palatium_ai.application.services.turn_recall_context import get_turn_recall_context
from palatium_ai.core.exceptions import ClarifyError
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.adaptive_grounding import is_adaptive_grounding_enabled
from palatium_ai.core.observability.hop_timings import get_hop_collector
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.span_names import (
    NODE_ANALYST,
    NODE_ATTACHMENT_SELECTION,
    NODE_CODER,
    NODE_CONTEXT_ENRICHER_CONTINUATION,
    NODE_CONTEXT_ENRICHER_WEAVING,
    NODE_CRITIC,
    NODE_FORMATTER,
    NODE_IDENTITY_REPLY,
    NODE_INTENT,
    NODE_MEMORY_MUTATION,
    NODE_PARALLEL_WORKERS,
    NODE_QUALITY_REVISION,
    NODE_RESEARCHER,
    NODE_SUPERVISOR,
)
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.core.types.graph_nodes import (
    NODE_ANALYST as GRAPH_NODE_ANALYST,
    NODE_ATTACHMENT_SELECTION as GRAPH_NODE_ATTACHMENT_SELECTION,
    NODE_CODER as GRAPH_NODE_CODER,
    NODE_CONTEXT_ENRICHER_CONTINUATION as GRAPH_NODE_CONTINUATION,
    NODE_CONTEXT_ENRICHER_WEAVING as GRAPH_NODE_WEAVING,
    NODE_CRITIC as GRAPH_NODE_CRITIC,
    NODE_FORMATTER as GRAPH_NODE_FORMATTER,
    NODE_IDENTITY_REPLY as GRAPH_NODE_IDENTITY_REPLY,
    NODE_INTENT_CLASSIFIER as GRAPH_NODE_INTENT,
    NODE_MEMORY_MUTATION as GRAPH_NODE_MEMORY_MUTATION,
    NODE_PARALLEL_WORKERS as GRAPH_NODE_PARALLEL_WORKERS,
    NODE_QUALITY_REVISION as GRAPH_NODE_QUALITY_REVISION,
    NODE_RESEARCHER as GRAPH_NODE_RESEARCHER,
    NODE_SUPERVISOR as GRAPH_NODE_SUPERVISOR,
    GraphNodeId,
)
from palatium_ai.domain.agents import FormatterTaskResult
from palatium_ai.domain.agents.analyst import AnalystInput
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.evidence import WorkerResult
from palatium_ai.domain.agents.execution import (
    ANALYST_STRATEGIES,
    CODER_STRATEGIES,
    RESEARCHER_STRATEGIES,
    WORKER_STRATEGIES,
)
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.intent import IntentClassifierInput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.agents.researcher import (
    CLARIFICATION_DIALOG_WITHHELD,
    CLARIFICATION_SOURCE_REQUIRED,
    GROUNDING_REQUIRED_NO_EVIDENCE,
    ResearcherInput,
    ResearcherTaskResult,
)
from palatium_ai.domain.attachments.context import AttachmentTurnContext, mime_kind
from palatium_ai.domain.integrations.tool_access import CONNECTOR_BLOCK_REASONS
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.contextualizer import ContextualizerInput, ContextualizerTaskResult
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection
from palatium_ai.domain.memory.recall import MemoryRecallBundle
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies import ContinuityPolicy, MemoryRecallPolicy
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy
from palatium_ai.domain.policies.composer_mode import ComposerModePolicy
from palatium_ai.domain.policies.contextualizer_rewrite import RewriteAcceptance, RewriteAcceptancePolicy
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.grounding import GroundingPolicy
from palatium_ai.domain.policies.hop_budget import HopBudgetPolicy
from palatium_ai.domain.policies.intent_retry import IntentRetryPolicy, intent_failure_kind
from palatium_ai.domain.policies.memory_recall import MemoryRecallDecision
from palatium_ai.domain.policies.meta_answer import MetaAnswerPolicy
from palatium_ai.domain.policies.parallel_workers import ParallelWorkerPolicy
from palatium_ai.domain.policies.rewrite_coverage import RewriteCoverage, RewriteCoveragePolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.policies.types import SUBSTANTIVE_USER_PAYLOAD_CHARS, TRANSFORMATION_DEFAULT
from palatium_ai.domain.policies.uncertainty import UncertaintyPolicy, UncertaintySignals

if TYPE_CHECKING:
    from palatium_ai.application.agents.analyst import AnalystAgent
    from palatium_ai.application.agents.coder import CoderAgent
    from palatium_ai.application.agents.context_enricher import ContextualizerAgent, ContextWeaverAgent
    from palatium_ai.application.agents.critic import CriticAgent
    from palatium_ai.application.agents.formatter import FormatterAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.intent_classifier import IntentClassifierAgent
    from palatium_ai.application.agents.researcher import ResearcherAgent
    from palatium_ai.application.agents.supervisor import SupervisorAgent
    from palatium_ai.application.services.attachment_prepare import AttachmentPrepareService
    from palatium_ai.application.services.memory_mutation import MemoryMutationGate
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
    from palatium_ai.domain.types.intent import IntentClassifierOutput

logger = get_logger(__name__)


def _thread_context(state: AgentGraphState) -> AgentContext:
    return AgentContext(
        thread_id=selectors.resolved_thread_id(state),
        user_id=(state.get("user_id") or "").strip() or None,
        org_id=(state.get("org_id") or "").strip() or None,
    )


def _trace_id(state: AgentGraphState) -> str:
    trace_id = state.get("trace_id")
    if isinstance(trace_id, str) and trace_id.strip():
        return trace_id
    return selectors.require_task_id(state)


def _memory_hints_after_dialog_correction(
    memory_hints: tuple[str, ...],
    window: DialogTurnWindow | None,
) -> tuple[str, ...]:
    """Drop scratchpad/medium claims the dialog already corrected (W10 2b)."""
    if window is None or not window.turns:
        return memory_hints
    from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy

    return DialogCorrectionPolicy.filter_superseded_texts(memory_hints, window.turns)


def _record_rewrite_hint_drops(recall: MemoryRecallBundle) -> None:
    """Count withheld hints by source — the graph share is the provenance debt's size.

    ``recall.rewrite_hint_texts`` silently drops everything that is neither a thread pin
    nor ``verified``; that is correct (I22) but invisible. The ratio against
    ``palatium_memory_recall_source_total{source="graph"}`` says how many graph facts the
    rewrite never saw: since the node records provenance (plan §16), that share is the
    fraction of graph facts that are not ``verified``, not all of them.
    """
    for source in recall.rewrite_dropped_hint_sources:
        agent_metrics.record_memory_rewrite_hint_dropped(source=source)


async def _probe_names_thread_file(text: str) -> bool:
    """True when the turn's attachment resolver says ``text`` names a thread file."""
    ask = text.strip()
    if not ask:
        return False
    attach_ctx = get_turn_attachment_context()
    if attach_ctx is None or attach_ctx.names_thread_file is None:
        return False
    try:
        return bool(await attach_ctx.names_thread_file(ask))
    except Exception:  # probe is an optimisation; never fail the turn (030.8)
        logger.exception("attachment.names_thread_file_probe_failed")
        return False


def _prior_user_ask_for_file_inherit(window: DialogTurnWindow) -> str | None:
    """Most recent non-HITL user ask — candidate identity for a short follow-up."""
    for turn in reversed(window.turns):
        if turn.role != "user":
            continue
        text = turn.content.strip()
        if not text or "HITL_CHOICE_RESUME" in text:
            continue
        return text
    return None


async def _align_thread_file_named_to_effective(
    *,
    state: AgentGraphState,
    effective_user_text: str,
    raw_ask: str,
    raw_user: str | None,
    window: DialogTurnWindow,
    slot_filled: bool,
    thread_file_named: bool,
    routing_intent: EffectiveRoutingIntent,
    output: ContextualizerOutput | None,
    raw_intent: IntentClassifierOutput | None,
    entry_has_attachments: bool,
    entry_has_thread_files: bool,
) -> tuple[bool, EffectiveRoutingIntent]:
    """F2: re-probe identity on the ask workers will see; remap routing if it flips."""
    named_for_workers = await _resolve_thread_file_named_for_continuity(
        entry_named=bool(state.get("thread_file_named")),
        rewritten=effective_user_text,
        choice_slot_filled=slot_filled,
        raw_ask=raw_ask,
        window=window,
    )
    if named_for_workers == thread_file_named:
        return thread_file_named, routing_intent
    remapped = resolve_routing_intent(
        contextualizer=output,
        dialog=window,
        raw_intent=raw_intent,
        has_turn_attachments=entry_has_attachments,
        user_text=raw_user,
        thread_file_named=named_for_workers,
        has_thread_files=entry_has_thread_files,
        session_org_id=(state.get("org_id") or "").strip() or None,
    )
    return named_for_workers, remapped


async def _resolve_thread_file_named_for_continuity(
    *,
    entry_named: bool,
    rewritten: str,
    choice_slot_filled: bool,
    raw_ask: str,
    window: DialogTurnWindow,
) -> bool:
    """Re-probe filename identity after Contextualizer / choice resume (055).

    Entry ``thread_file_named`` is computed from the raw envelope. HITL choice
    resume and Contextualizer rewrites put the file title in ``rewritten_query``;
    without a second probe Continuity never promotes storage re-read and the
    worker answers «файл не приложен» while the shelf still lists the doc.

    Callers that already know ``effective_user_text`` must pass that string as
    ``rewritten`` (F2): probing a discarded ballooned rewrite leaves named=True
    while workers see the raw ask.
    """
    if entry_named and not choice_slot_filled:
        return True
    probes: list[str] = []
    rewritten_ask = rewritten.strip()
    if rewritten_ask and rewritten_ask != raw_ask:
        probes.append(rewritten_ask)
    if choice_slot_filled:
        prior = _prior_user_ask_for_file_inherit(window)
        if prior and prior not in probes:
            probes.append(prior)
    for probe in probes:
        if await _probe_names_thread_file(probe):
            return True
    return entry_named


async def _maybe_inherit_prior_file_ask(
    *,
    routing_intent: EffectiveRoutingIntent,
    thread_file_named: bool,
    rewritten: str,
    raw_ask: str,
    raw_user: str | None,
    window: DialogTurnWindow,
    entry_has_attachments: bool,
    entry_has_thread_files: bool,
    output: ContextualizerOutput | None,
    raw_intent: IntentClassifierOutput | None,
    session_org_id: str | None = None,
    active_goal: str | None = None,
) -> tuple[EffectiveRoutingIntent, bool, str]:
    """Short elliptical follow-up: promote thread_file and fold prior ask into text.

    Short / elliptical follow-up after a file-bound ask: Continuity may already
    promote ``thread_file`` (prior turn carried the upload), or recover refers
    without a filename in the raw ask. Inherit the prior user ask so storage
    re-read and effective_user_text keep identity; prefer prior+raw over a
    ballooned rewrite that invents out-of-file clauses (055 / alive).
    """
    rewritten_for_effective = rewritten
    prior_file_ask = _prior_user_ask_for_file_inherit(window)
    short_elliptical = 0 < len(raw_ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS
    expand_over_file = (
        short_elliptical
        and not entry_has_attachments
        and entry_has_thread_files
        and routing_intent.transformation.strip() == "expand"
        and ContinuityPolicy.prior_user_turn_was_file_bound(window)
    )
    continue_over_goal = (
        "continue over user_goal" in routing_intent.reasoning
        or "recovered continue ask over user_goal" in routing_intent.reasoning
    )
    needs_file_inherit = (
        short_elliptical
        and not entry_has_attachments
        and prior_file_ask is not None
        and (
            routing_intent.file_reference == "thread_file"
            or "recovered short follow-up over prior" in routing_intent.reasoning
            or "recovered elliptical expand over file" in routing_intent.reasoning
            or continue_over_goal
            or expand_over_file
        )
    )
    if needs_file_inherit and routing_intent.file_reference != "thread_file":
        # Filename probe is optional: holdout briefs omit «файл»/name, but the prior
        # turn still carried the upload — remount thread_file for expand (alive).
        named_prior = await _probe_names_thread_file(prior_file_ask or "")
        if named_prior or expand_over_file:
            thread_file_named = True
            # Keep raw_ask as Continuity user_text (rewrite-gate). Identity comes
            # only from thread_file_named; the prior ask is folded into effective
            # text so Researcher hint_text still carries the filename (055).
            routing_intent = resolve_routing_intent(
                contextualizer=output,
                dialog=window,
                raw_intent=raw_intent,
                has_turn_attachments=entry_has_attachments,
                user_text=raw_user,
                thread_file_named=True,
                has_thread_files=entry_has_thread_files,
                session_org_id=session_org_id,
                active_goal=active_goal,
            )
    if needs_file_inherit and routing_intent.file_reference == "thread_file" and prior_file_ask:
        llm_coverage = RewriteCoveragePolicy.inspect(user_text=raw_ask, rewritten=rewritten)
        if (
            llm_coverage.ballooned
            or llm_coverage.inventing_enrichment
            or "recovered short follow-up over prior" in routing_intent.reasoning
        ):
            # Prefer prior+raw over an inventing LLM rewrite (content_added budget).
            rewritten_for_effective = f"{prior_file_ask}\n{raw_ask}".strip()
    return routing_intent, thread_file_named, rewritten_for_effective


async def _apply_sticky_attachment_rehydrate(
    *,
    routing_intent: EffectiveRoutingIntent,
    refers_to_prior: bool,
    entry_has_attachments: bool,
    entry_untrusted_context: str,
    window: DialogTurnWindow,
    choice_slot_filled: bool = False,
    user_text: str | None = None,
) -> tuple[str, bool, bool]:
    """SB2: rehydrate dialog-bound attachments after Continuity (not sticky poison).

    Returns ``(fenced_context, clear_pending, rehydrate_lost_file)``.
    ``rehydrate_lost_file`` is True when Continuity/sticky expected storage ids but the
    fence stayed empty — callers must raise grounding to ``required`` so the turn
    refuses instead of inventing prose over a missing file (I2 / alive).
    The clear flag also owns sticky *state* (SPEC-002 §5): clearing the session mirror
    while ``turn_state`` still names a document would re-open the stale "with which
    file are we working" on the next turn (055), so the caller clears both.
    """
    rehydrate = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind=routing_intent.continuation_kind,
        refers_to_prior=refers_to_prior,
        has_turn_attachments=entry_has_attachments,
        dialog=window,
        prior_context=routing_intent.prior_context,
        trust_prior_for_workers=routing_intent.trust_prior_for_workers,
        transformation=routing_intent.transformation,
        choice_slot_filled=choice_slot_filled,
        file_reference=routing_intent.file_reference,
        user_text=user_text,
    )
    agent_metrics.record_attachment_sticky(action=rehydrate.reason)
    # Not `attachment.build_turn_context`: that name is the traced span of the actual
    # service call, so reusing it here made one decision look like a duplicated read (P5).
    logger.info(
        "attachment.sticky_decision",
        rehydrate_source=rehydrate.rehydrate_source,
        rehydrate_reason=rehydrate.reason,
        attachment_count=len(rehydrate.attachment_ids),
    )
    untrusted_context = entry_untrusted_context
    attach_ctx = get_turn_attachment_context()
    if rehydrate.clear_pending and attach_ctx is not None and attach_ctx.clear_pending is not None:
        await attach_ctx.clear_pending()
    expected_ids = bool(rehydrate.attachment_ids) and not entry_has_attachments
    applied = False
    if expected_ids and attach_ctx is not None and attach_ctx.rehydrate is not None:
        fenced = await attach_ctx.rehydrate(rehydrate.attachment_ids)
        if fenced.strip():
            untrusted_context = fenced
            applied = True
            agent_metrics.record_attachment_sticky(action="rehydrate_applied")
        else:
            agent_metrics.record_attachment_sticky(action="rehydrate_empty")
            logger.warning(
                "attachment.sticky_rehydrate_empty",
                rehydrate_reason=rehydrate.reason,
                attachment_count=len(rehydrate.attachment_ids),
            )
    rehydrate_lost_file = expected_ids and not applied and not (untrusted_context or "").strip()
    return untrusted_context, rehydrate.clear_pending, rehydrate_lost_file


async def _recall_after_continuity_remap(
    state: AgentGraphState,
    *,
    recall: MemoryRecallBundle | None,
    intent_decision: MemoryRecallDecision,
    routing_intent: EffectiveRoutingIntent,
    effective_user_text: str,
    has_turn_attachments: bool = False,
) -> MemoryRecallBundle | None:
    """SB3: fill durable recall when Continuity remapped kind after Intent skipped/narrowed."""
    routed_decision = MemoryRecallPolicy.apply_pin_hygiene(
        MemoryRecallPolicy.decide(
            task_kind=routing_intent.task_kind,
            requires_mcp=routing_intent.requires_mcp,
            transformation=routing_intent.transformation,
            use_memory=bool(state.get("use_memory", True)),
        ),
        continuation_kind=routing_intent.continuation_kind,
        trust_prior_for_workers=routing_intent.trust_prior_for_workers,
        has_turn_attachments=has_turn_attachments,
    )
    recall_after = recall
    widened = routed_decision.kinds is None and intent_decision.kinds is not None
    if routed_decision.allowed and (not intent_decision.allowed or widened):
        return await _maybe_deferred_durable_recall(
            state,
            decision=routed_decision,
            existing_override=recall,
            query=effective_user_text,
        )
    if recall_after is not None and routed_decision.pin_kinds is not None:
        # Continuity/Intent disagree on the transform / topic axis: the earlier recall
        # may carry task facts and pinned asks. Narrow the bundle instead of a second
        # durable query (060/055) — stale pins must not steer a new topic or fence.
        return recall_after.restrict_kinds(
            kinds=routed_decision.kinds,
            pin_kinds=routed_decision.pin_kinds,
        )
    return recall_after


def _accepted_ask(
    *,
    task_id: str,
    raw_ask: str,
    rewritten: str,
    continuation_kind: str,
    coverage: RewriteCoverage,
    has_assistant_prior: bool,
    recent_context: str = "",
) -> str:
    """Ask the turn will use: the rewrite only when the turn is unreadable without it.

    Step 2 / G2. The decision is structural — typed turn axes plus counts, never a phrase
    list — and it is logged on every turn with the reason and the diff counts only.
    Ballooning / inventing on a *continuation* stays telemetry (owner decision
    2026-12-08): expanding an elliptical reply is Contextualizer's job (canon 055). Only
    a self-contained turn is rolled back to the person's words.

    Seam 3a (owner step 4): ``recent_context`` is the verbatim text of the last dialog
    turns. A rewrite may still reach back to an antecedent named there, but a document
    object that appears neither in the ask nor in that window is an invented request and
    the person's words are used instead. A self-profile ask («мой отдел») is never
    rewritten at all: the referent is the asker, not the thread.
    """
    acceptance = RewriteAcceptancePolicy.decide(
        raw_ask=raw_ask,
        rewritten=rewritten,
        has_assistant_prior=has_assistant_prior,
        continuation_kind=continuation_kind,
        coverage=coverage,
        recent_context=recent_context,
    )
    _record_rewrite_acceptance(
        task_id=task_id,
        continuation_kind=continuation_kind,
        acceptance=acceptance,
        coverage=coverage,
    )
    if acceptance.accept or not raw_ask:
        return rewritten
    return raw_ask


def _recent_dialog_context(window: object, *, limit: int = 2) -> str:
    """Verbatim text of the last ``limit`` user/assistant turns (for the rewrite gate).

    Seam 3a needs the antecedents the rewrite may legitimately reach back to. Only the
    recent window is used so an old document name cannot license a new invented request.
    """
    turns = getattr(window, "turns", ()) or ()
    recent = [str(getattr(turn, "text", "") or "") for turn in tuple(turns)[-(limit * 2) :]]
    return "\n".join(text for text in recent if text.strip())


def _record_rewrite_acceptance(
    *,
    task_id: str | None,
    continuation_kind: str,
    acceptance: RewriteAcceptance,
    coverage: RewriteCoverage,
) -> None:
    """Log the self-containment decision (step 2 / G2) with counts, never ask text.

    The share of rejected rewrites is the denominator the owner asked to watch: it says
    how often the model restated a request that was already complete. ``reason`` names
    the structural axis (``no_assistant_prior`` / ``self_contained:new_topic`` /
    ``prior_dependent:answer`` …), so a reviewer can split "we stopped a leak" from
    "we stopped a rewrite that was needed".
    """
    logger.info(
        "contextualizer.rewrite_acceptance",
        task_id=task_id,
        continuation_kind=continuation_kind,
        accepted=acceptance.accept,
        reason=acceptance.reason,
        **coverage.counts(),
    )


def _apply_rewrite_coverage(
    *,
    task_id: str | None,
    coverage: RewriteCoverage,
    continuation_kind: str,
    raw_ask: str,
    rewritten: str,
    effective_user_text: str,
    has_turn_attachments: bool,
    result: ContextualizerTaskResult,
) -> ContextualizerTaskResult:
    """Log the rewrite diff; mark a contract-violating rewrite partial (D2/055).

    The diff is structural (counts only) and is written on **every** rewrite: the audit
    needs a denominator for the ballooning share, not only the flagged turns. A rewrite
    that lost a requirement of the user's ask is a contract violation, so the result is
    ``partial`` with a visible reason — never a silent skip. On an upload turn the raw
    ask is the design decision, not a defect, so no defect is recorded there.
    """
    rewrite_effective = effective_user_text == rewritten.strip()
    logger.info(
        "contextualizer.rewrite_applied",
        task_id=task_id,
        continuation_kind=continuation_kind,
        # Sprint D: strip/case/punct alone must not look like a rewrite when
        # content_added and added_chars stay at zero (alive log contradiction).
        changed=RewriteCoveragePolicy.rewrite_changed(
            user_text=raw_ask,
            rewritten=rewritten,
            coverage=coverage,
        ),
        effective="rewritten" if rewrite_effective else "raw",
        **coverage.counts(),
    )
    if has_turn_attachments:
        return result
    # F3: enrichment that kept the rewritten ask (content_dropped==0) is not a
    # dropped-requirement defect — only real stem loss or a rollback to raw is.
    if coverage.requirement_dropped and (coverage.content_dropped > 0 or not rewrite_effective):
        logger.warning(
            "contextualizer.rewrite_dropped_user_ask",
            task_id=task_id,
            effective="raw",
            **coverage.counts(),
        )
        agent_metrics.record_error("context_enricher", "continuation_rewrite_dropped_ask")
        return result.model_copy(
            update={
                "status": "partial",
                "requires_review": True,
                "error": (
                    f"rewrite dropped {len(coverage.lost_units)} of {len(coverage.units)} "
                    "requirement units; effective ask rebuilt from user text"
                ),
            },
        )
    if coverage.ballooned and not rewrite_effective:
        # Self-contained ask: the rewrite added requirements the user never spoke.
        # The ask stays the user's; the balloon is counted so the audit sees it.
        agent_metrics.record_error("context_enricher", "continuation_rewrite_ballooned")
    return result


def _sync_grounded_prior_excerpt(
    *,
    output: ContextualizerOutput | None,
    result: ContextualizerTaskResult,
    window: DialogTurnWindow,
    routing_intent: EffectiveRoutingIntent,
) -> tuple[ContextualizerOutput | None, ContextualizerTaskResult]:
    """Sprint B: fill missing/ungrounded excerpt after Continuity remaps answer/format."""
    require_excerpt = routing_intent.continuation_kind in {"answer", "format"} or (
        output is not None and bool(output.refers_to_prior)
    )
    synced = ContinuityPolicy.ensure_grounded_excerpt(output, window, require_prior=require_excerpt)
    if synced is not None and synced is not output:
        return synced, result.model_copy(update={"output": synced})
    return output, result


def _report_ungrounded_prior_excerpt(
    state: AgentGraphState,
    output: object | None,
    window: DialogTurnWindow,
) -> None:
    """C9: measure an excerpt that is not a verbatim quote of a dialog turn.

    ``prior_assistant_excerpt`` is the one prior branch the rewrite gate never saw, so a
    paraphrase there would ride to the writer as source. ``ContinuityPolicy`` now drops
    it, and this line is the denominator: how often the model composes instead of quotes.
    Only the length is logged — the excerpt is dialog text (020).
    """
    excerpt = getattr(output, "prior_assistant_excerpt", None) if output is not None else None
    if not isinstance(excerpt, str) or not excerpt.strip():
        return
    candidate = excerpt.strip()
    if ContinuityPolicy.excerpt_is_grounded(candidate, window):
        return
    logger.warning(
        "contextualizer.excerpt_ungrounded",
        task_id=state.get("task_id"),
        excerpt_chars=len(candidate),
        dialog_turns=len(window.turns),
    )
    agent_metrics.record_error("context_enricher", "prior_excerpt_not_verbatim")


@traceable(name=NODE_CONTEXT_ENRICHER_CONTINUATION)
async def continuation_node(
    state: AgentGraphState,
    agent: ContextualizerAgent,
    harness: Harness,
) -> AgentGraphState:
    """Rewrite follow-ups after Intent (task_kind known → ContextualizerPolicy can skip LLM)."""

    async def run() -> tuple[AgentGraphState, object]:
        window = state.get("dialog_window") or DialogTurnWindow(
            thread_id=selectors.resolved_thread_id(state),
            turns=(),
        )
        classification = state.get("classification")
        raw_intent = classification.output if classification is not None else None
        # Track P: composer mode pills raise floors before Continuity remaps axes.
        raw_intent = ComposerModePolicy.apply(raw_intent, state.get("composer_mode"))
        intent_task_kind = raw_intent.task_kind if raw_intent is not None else None
        intent_requires_mcp = bool(raw_intent.requires_mcp) if raw_intent is not None else False
        intent_transformation = raw_intent.transformation if raw_intent is not None else TRANSFORMATION_DEFAULT
        entry_untrusted_context = state.get("untrusted_context") or ""
        # Level 0: presence is decided by the typed attachment state, not by whether
        # a budgeted string happened to survive a trim (the old false-negative).
        entry_has_attachments = selectors.has_attachment_context(state)
        intent_decision = MemoryRecallPolicy.apply_pin_hygiene(
            MemoryRecallPolicy.decide(
                task_kind=intent_task_kind,
                requires_mcp=intent_requires_mcp,
                transformation=intent_transformation,
                use_memory=bool(state.get("use_memory", True)),
            ),
            has_turn_attachments=entry_has_attachments,
        )
        recall = await _maybe_deferred_durable_recall(
            state,
            decision=intent_decision,
        )
        if recall is not None:
            _record_rewrite_hint_drops(recall)
        memory_hints = _memory_hints_after_dialog_correction(
            # Only thread pins and verified facts may shape the rewritten ask: an
            # extract hypothesis must not become part of the user's request (ADR 0008).
            recall.rewrite_hint_texts if recall is not None else (),
            window,
        )
        budget = state.get("prompt_budget") or MemoryPromptBudget()
        intent_caps = tuple(raw_intent.candidate_capabilities) if raw_intent is not None else ()
        task_input = ContextualizerInput(
            task_id=selectors.require_task_id(state),
            user_text=selectors.resolved_user_text(state),
            dialog_window=window,
            memory_hints=memory_hints,
            prompt_budget=budget,
            task_kind=intent_task_kind,
            requires_mcp=intent_requires_mcp,
            candidate_capabilities=intent_caps,
            has_attachment_context=entry_has_attachments,
        )
        agent_input = contextualizer_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=selectors.resolved_thread_id(state),
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = contextualizer_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        from palatium_ai.domain.memory.contextualizer import ContextualizerOutput

        raw_output = getattr(result, "output", None)
        output = raw_output if isinstance(raw_output, ContextualizerOutput) else None
        _report_ungrounded_prior_excerpt(state, output, window)
        rewritten = output.rewritten_query if output is not None else selectors.resolved_user_text(state)
        raw_user = state.get("user_text")
        raw_ask = (raw_user if isinstance(raw_user, str) else "").strip()
        slot_filled_for_sticky = bool(getattr(output, "choice_slot_filled", False)) if output is not None else False
        thread_file_named = await _resolve_thread_file_named_for_continuity(
            entry_named=bool(state.get("thread_file_named")),
            rewritten=rewritten,
            choice_slot_filled=slot_filled_for_sticky,
            raw_ask=raw_ask,
            window=window,
        )
        entry_has_thread_files = bool(state.get("has_thread_files")) or AttachmentStickinessPolicy.thread_has_files(window)
        session_org_id = (state.get("org_id") or "").strip() or None
        task_state = state.get("task_state")
        active_goal = task_state.user_goal if task_state is not None and task_state.is_open else None
        routing_intent = resolve_routing_intent(
            contextualizer=output,
            dialog=window,
            raw_intent=raw_intent,
            has_turn_attachments=entry_has_attachments,
            user_text=raw_user if isinstance(raw_user, str) else None,
            thread_file_named=thread_file_named,
            has_thread_files=entry_has_thread_files,
            session_org_id=session_org_id,
            active_goal=active_goal,
        )
        routing_intent, thread_file_named, rewritten_for_effective = await _maybe_inherit_prior_file_ask(
            routing_intent=routing_intent,
            thread_file_named=thread_file_named,
            rewritten=rewritten,
            raw_ask=raw_ask,
            raw_user=raw_user if isinstance(raw_user, str) else None,
            window=window,
            entry_has_attachments=entry_has_attachments,
            entry_has_thread_files=entry_has_thread_files,
            output=output,
            raw_intent=raw_intent,
            session_org_id=session_org_id,
            active_goal=active_goal,
        )
        output, result = _sync_grounded_prior_excerpt(
            output=output,
            result=result,
            window=window,
            routing_intent=routing_intent,
        )
        # Prefer Continuity trust over raw Contextualizer refers_to_prior — recovery of
        # false new_topic sets trust without rewriting the frozen Contextualizer output.
        rehydrate_refers = (
            routing_intent.trust_prior_for_workers
            if routing_intent.continuation_kind in {"answer", "format"}
            else bool(output.refers_to_prior if output is not None else False)
        )
        untrusted_context, pending_cleared, rehydrate_lost_file = await _apply_sticky_attachment_rehydrate(
            routing_intent=routing_intent,
            refers_to_prior=rehydrate_refers,
            entry_has_attachments=entry_has_attachments,
            entry_untrusted_context=entry_untrusted_context,
            window=window,
            choice_slot_filled=slot_filled_for_sticky,
            user_text=raw_ask or None,
        )
        if rehydrate_lost_file and routing_intent.grounding != "required":
            # Sticky expected the file but storage returned empty — raise grounding so
            # workers refuse instead of inventing (I2). Only raises, never demotes.
            lost_reason = (f"{(routing_intent.grounding_reason or '').rstrip()}; sticky rehydrate empty→required (file lost)")[
                :500
            ]
            routing_intent = routing_intent.model_copy(
                update={"grounding": "required", "grounding_reason": lost_reason},
            )

        # D2/055: the rewrite is measured against the ask it claims to restate. The
        # diff is structural (counts only) and is logged on every rewrite — the audit
        # needs a denominator for the ballooning share, not just the flagged turns.
        coverage = RewriteCoveragePolicy.inspect(user_text=raw_ask, rewritten=rewritten_for_effective)
        # Step 2 / G2: a self-contained turn keeps the user's own words. The measurement
        # above still sees the model rewrite, so the audit keeps its ballooning
        # denominator even when the gate replaced the text (see ``_accepted_ask``).
        ask_for_effective = _accepted_ask(
            task_id=selectors.require_task_id(state),
            raw_ask=raw_ask,
            rewritten=rewritten_for_effective,
            continuation_kind=routing_intent.continuation_kind,
            coverage=coverage,
            has_assistant_prior=any(turn.role == "assistant" for turn in window.turns),
            recent_context=_recent_dialog_context(window),
        )
        effective_user_text = ContinuityPolicy.resolve_effective_user_text(
            raw_user_text=raw_ask,
            rewritten_query=ask_for_effective,
            has_turn_attachments=entry_has_attachments or bool(untrusted_context.strip()),
            continuation_kind=routing_intent.continuation_kind,
        )
        effective_user_text = _fold_task_state_into_ask(task_state, raw_ask=raw_ask, effective=effective_user_text)
        thread_file_named, routing_intent = await _align_thread_file_named_to_effective(
            state=state,
            effective_user_text=effective_user_text,
            raw_ask=raw_ask,
            raw_user=raw_user if isinstance(raw_user, str) else None,
            window=window,
            slot_filled=slot_filled_for_sticky,
            thread_file_named=thread_file_named,
            routing_intent=routing_intent,
            output=output,
            raw_intent=raw_intent,
            entry_has_attachments=entry_has_attachments,
            entry_has_thread_files=entry_has_thread_files,
        )
        result = _apply_rewrite_coverage(
            task_id=state.get("task_id"),
            coverage=coverage,
            continuation_kind=routing_intent.continuation_kind,
            raw_ask=raw_ask,
            rewritten=rewritten_for_effective,
            effective_user_text=effective_user_text,
            has_turn_attachments=entry_has_attachments,
            result=result,
        )
        recall_after = await _recall_after_continuity_remap(
            state,
            recall=recall,
            intent_decision=intent_decision,
            routing_intent=routing_intent,
            effective_user_text=effective_user_text,
            has_turn_attachments=entry_has_attachments,
        )
        if raw_intent is not None:
            # §4: attach resolved uncertainty disposition after Continuity remap (contract field).
            has_prior = bool(window.turns)
            slot_filled = bool(getattr(output, "choice_slot_filled", False)) if output is not None else False
            prior_grounds = (
                routing_intent.trust_prior_for_workers and routing_intent.continuation_kind in {"answer", "format"}
            ) or slot_filled
            raw_intent = UncertaintyPolicy.with_disposition(
                raw_intent,
                UncertaintySignals(
                    task_kind=routing_intent.task_kind,
                    underspecification_kind=routing_intent.underspecification_kind,
                    requires_user_choice=routing_intent.requires_user_choice,
                    confidence=raw_intent.confidence,
                    grounding=routing_intent.grounding,
                    has_prior_dialog=has_prior,
                    has_attachment_context=entry_has_attachments,
                    prior_grounds_answer=prior_grounds,
                    ambiguous_reference_without_prior=(
                        not has_prior
                        and routing_intent.continuation_kind in {"answer", "format"}
                        and not (routing_intent.prior_context or "").strip()
                    ),
                ),
            )
        update: AgentGraphState = {
            "contextualization": result,
            "effective_user_text": effective_user_text,
            "routing_intent": routing_intent,
            "untrusted_context": untrusted_context,
            "thread_file_named": thread_file_named,
        }
        if pending_cleared:
            # Same decision, one owner: the sticky policy dropped the file for this turn, so
            # the turn's document must go with it — otherwise the next turn reads a stale
            # ``active_document_id`` and paints ACTIVE DOCUMENT for an unrelated ask (055).
            attach_state = state.get("turn_state")
            if attach_state is not None:
                update["turn_state"] = attach_state.model_copy(
                    update={"resolved_attachments": (), "active_document_id": None},
                )
        if classification is not None and raw_intent is not None:
            update["classification"] = classification.model_copy(update={"output": raw_intent})
        if recall_after is not None:
            update["memory_recall"] = recall_after
        # The Intent row was bound before Continuity could correct the turn. Two corrections
        # need a higher ceiling, and both are "raise, never lower" (F4 — a second ``bind``
        # would only log ``rebound`` and keep the first numbers):
        #   * transformation=expand → the expand overlay (6 calls / 25s);
        #   * task-kind remap (false clarify → knowledge_request) → the corrected row.
        # Without the second one a corrected turn had ONE call in the bank, spent by the
        # classifier, so the worker was skipped and the deterministic writer echoed the
        # user's own sentence as the answer.
        corrected_kind = routing_intent.task_kind
        raw_kind = getattr(raw_intent, "task_kind", None) if raw_intent is not None else None
        if routing_intent.transformation.strip() == "expand" or (raw_kind is not None and corrected_kind != raw_kind):
            from palatium_ai.application.orchestration import policy as turn_policy_mod
            from palatium_ai.application.orchestration.turn_budget import raise_current_turn_budget

            raise_current_turn_budget(
                turn_policy_mod.turn_policy_for_transformation(
                    corrected_kind,
                    routing_intent.transformation,
                ),
            )
        return update, result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_CONTINUATION, state=state, run=run)


async def _maybe_deferred_durable_recall(
    state: AgentGraphState,
    *,
    decision: object,
    existing_override: MemoryRecallBundle | None = None,
    query: str | None = None,
) -> MemoryRecallBundle | None:
    """P1.5 + SB3: durable recall when MemoryRecallPolicy allows (Intent or Continuity).

    ``query`` overrides the raw ask with the Contextualizer's standalone rewrite once
    it exists: an anaphoric follow-up has no retrievable terms of its own.
    """
    existing = existing_override if existing_override is not None else state.get("memory_recall")
    allowed = bool(getattr(decision, "allowed", False))
    reason = str(getattr(decision, "reason", "unknown"))
    kinds = getattr(decision, "kinds", None)
    pin_kinds = getattr(decision, "pin_kinds", None)
    if not allowed:
        logger.info("memory_recall.skipped", reason=reason)
        agent_metrics.record_memory_recall_source(source="skipped_policy")
        return existing

    ctx = get_turn_recall_context()
    if ctx is None or ctx.memory_port is None:
        return existing

    recall_query: str = (query or "").strip() or ctx.query
    return await recall_for_thread(
        ctx.memory_port,
        thread_id=ctx.thread_id,
        query=recall_query,
        user_id=ctx.user_id,
        org_id=ctx.org_id,
        limit=ctx.limit,
        max_chars=ctx.max_chars,
        min_confidence=ctx.min_confidence,
        scratchpad=ctx.scratchpad,
        kinds=kinds,
        pin_kinds=pin_kinds,
        graph_write=ctx.graph_write,
        as_of=ctx.as_of,
        origin_ceiling=ctx.origin_ceiling,
    )


def _degraded_intent_output() -> IntentClassifierOutput:
    """The label a *broken* classifier leaves behind: answer, do not interrogate.

    ``ContinuityPolicy`` reads an absent label as ``clarification_needed``, so every
    gateway hiccup on the Intent hop used to be rendered as the same «уточните запрос»
    line — the user saw a canned question they never asked, on unrelated asks (live run
    2026-11-25). The documented degradation is the default answer path (055, see
    ``INTENT_CLASSIFIER_CONFIG``): the turn attempts an answer and grounding/refusal
    decides. A failure is still a failure for audit (``status="failure"``), but it must
    not manufacture a question.

    ``attachment_scope=single``: with several thread files the selection node mints a
    file-choice card instead of ``whole_set`` dumping every fence into the writer
    (live 2026-12-02: truncated classifier → both contracts + prior asks in one answer).
    """
    from palatium_ai.domain.types.intent import IntentClassifierOutput

    return IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="optional",
        grounding_reason="classification_failed",
        confidence=0.0,
        reasoning="classification_failed",
        attachment_scope="single",
    )


def _intent_retry_elapsed_ms() -> int:
    """Milliseconds since the turn's clock origin — the same instant the guard measures.

    A private ``monotonic()`` here would answer a different question than the budget it
    protects (050/Spec-007), so the origin comes from the bound slot, or from the hop
    collector before the slot exists (the Intent node *is* the first hop).
    """
    slot = current_turn_budget_slot()
    collector = get_hop_collector()
    if slot is not None:
        origin = slot.started_at_monotonic
    elif collector is not None:
        origin = collector.started_at_monotonic
    else:
        return 0
    return max(0, int((monotonic() - origin) * 1000))


async def _intent_with_one_retry(
    *,
    agent: IntentClassifierAgent,
    harness: Harness,
    agent_input: AgentInput,
) -> AgentOutput:
    """Ask the classifier once, and a second time only when D9-2 allows it.

    This is the single recording point of the retry path: ``intent_retry_total{outcome}``
    and ``intent_degraded_total{reason}`` are written here, so a later degradation counter
    elsewhere must not re-count the same turn (MASTER_PLAN §3.2.6 п.4–5).
    """
    first = await harness.execute_with_guardrails(agent, agent_input)
    failure = intent_failure_kind(status=first.status, error_message=first.error_message)
    if failure is None:
        return first
    gate = current_intent_retry_gate()
    decision = IntentRetryPolicy.decide(
        failure=failure,
        gate=gate,
        already_retried=False,
        elapsed_ms=_intent_retry_elapsed_ms(),
        narrowest_latency_ms=narrowest_bound_latency_ms(),
    )
    agent_metrics.record_intent_retry(decision.outcome)
    if decision.degraded_reason is not None:
        agent_metrics.record_intent_degraded(decision.degraded_reason)
    logger.info(
        "intent_retry_decision",
        intent_failure=failure,
        gate_reason=gate.reason,
        retry_outcome=decision.outcome,
        degraded_reason=decision.degraded_reason,
    )
    if not decision.retry:
        return first
    second = await harness.execute_with_guardrails(agent, agent_input)
    second_failure = intent_failure_kind(status=second.status, error_message=second.error_message)
    if second_failure is None:
        return second
    # The retry spent the turn's extra call and did not help: the turn is degraded by the
    # *second* failure, and the cap of one retry is not negotiable.
    agent_metrics.record_intent_retry("exhausted")
    agent_metrics.record_intent_degraded(second_failure)
    logger.info("intent_retry_exhausted", intent_failure=second_failure)
    return second


@traceable(name=NODE_INTENT)
async def intent_classifier_node(
    state: AgentGraphState,
    agent: IntentClassifierAgent,
    harness: Harness,
) -> AgentGraphState:
    """Classify raw user text first; Continuity runs in continuation after rewrite."""

    async def run() -> tuple[AgentGraphState, object]:
        dialog = state.get("dialog_window")
        text = state.get("effective_user_text") or selectors.resolved_user_text(state)
        has_prior = ContinuityPolicy.prior_assistant_content(None, dialog) is not None
        blocks = selectors.attachment_blocks(state)
        # Prefer pre-graph registry flag: dialog payloads age out of the window while
        # MinIO/DB rows remain (055 — Intent must not claim has_thread_files=false).
        has_thread_files = bool(state.get("has_thread_files")) or AttachmentStickinessPolicy.thread_has_files(dialog)
        task_input = IntentClassifierInput(
            task_id=selectors.require_task_id(state),
            text=text,
            continuation_kind=None,
            has_prior_dialog=has_prior,
            has_thread_files=has_thread_files,
            attachment_count=len(blocks),
            attachment_kinds=_attachment_kinds(blocks),
        )
        agent_input = intent_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=selectors.resolved_thread_id(state),
        )
        agent_output = await _intent_with_one_retry(agent=agent, harness=harness, agent_input=agent_input)
        result = intent_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        if result.output is None:
            # A broken classifier keeps its failure status for audit but must not reach
            # Continuity unlabelled: that path renders a canned clarify question nobody
            # asked. Substitute the degraded answer intent (see _degraded_intent_output).
            result = result.model_copy(update={"output": _degraded_intent_output()})
        # SPEC-007 §3: the row is known *now*, so this is the first instant a ceiling can be
        # bound. Requests already spent (the classifier's own) are in the meter, so the guard
        # sees the remainder, not a fresh allowance.
        if result.output is not None:
            from palatium_ai.application.agents.formatter.lead import emit_lead
            from palatium_ai.application.orchestration import policy
            from palatium_ai.application.orchestration.turn_budget import bind_current_turn_budget

            # A5: the status line is emitted at the first instant the axes are known —
            # after classification, before supervisor/worker. No model call, one frame.
            emit_lead(
                task_kind=result.output.task_kind,
                locale=selectors.resolved_response_locale(state),
                response_shape=result.output.response_shape,
                requires_mcp=result.output.requires_mcp,
                has_attachments=bool(blocks) or bool((state.get("untrusted_context") or "").strip()),
                user_text=text,
            )
            bind_current_turn_budget(
                policy.turn_policy(result.output.task_kind),
                task_kind=result.output.task_kind,
            )
        return cast("AgentGraphState", {"classification": result}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_INTENT, state=state, run=run)


@traceable(name=NODE_MEMORY_MUTATION)
async def memory_mutation_node(
    state: AgentGraphState,
    gate: MemoryMutationGate,
) -> AgentGraphState:
    """Explicit memory mutation: resolve the target, stage a HITL card.

    Agentless by design (060/070): the write is an MCP call that only runs after the
    human approves the card, so no worker or formatter may phrase this turn as done.
    A bare command ends the turn on the card preview; a mixed ask keeps the staged
    result in state so ``route_after_memory_mutation`` can let the pipeline answer the
    other half, and finalization re-attaches the card to that answer (055).
    """
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    kind = output.memory_mutation if output is not None else "none"
    result = await gate.handle(
        task_id=selectors.require_task_id(state),
        thread_id=selectors.resolved_thread_id(state),
        user_id=(state.get("user_id") or "").strip(),
        org_id=(state.get("org_id") or "").strip() or None,
        kind=kind,
        text=output.memory_text if output is not None else "",
        key=output.memory_key if output is not None else "",
        locale=str(state.get("response_locale") or ""),
    )
    return cast(
        "AgentGraphState",
        {"formatted": result, "memory_mutation_result": result, "answer_path": "memory_mutation"},
    )


@traceable(name=NODE_IDENTITY_REPLY)
async def identity_reply_node(state: AgentGraphState) -> AgentGraphState:
    """Answer a question about the user from the facts store — no model, no pipeline (I8).

    The logged defect was a persona answering for the user: "как меня зовут?" came back as
    "Меня зовут Palatium AI", because no component owned the *user's* facts. Routing the
    turn through researcher/critic/formatter would keep that failure possible — the answer
    is a stored fact, not a generated one. So the row ``identity_question`` is
    ``memory_lookup`` with no prose author, and this node is the whole answer path: read the
    profile, render it, end the turn. The row's single allowed call is the classifier that
    selected it (SPEC-004 §10 п.4, вариант (b)) — not a call on this path.

    The port comes from the turn-scoped ``TurnRecallContext`` — the same binding deferred
    recall uses, which is already ``None`` when ``use_memory=False`` (W11): personalization
    off yields an empty profile, so the reply asks for the name instead of surfacing a
    fact the user disabled.

    Address-preference applies («обращайся по имени») that land on this fast path still
    confirm with ``address_preference_ack`` («Хорошо, {firstName}»), not «Вас зовут …» (P3b).
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.services.identity_reply import (
        is_address_preference_reason,
        render_address_preference_ack,
    )
    from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock

    locale = selectors.resolved_response_locale(state) or "ru-RU"
    captured = selectors.resolved_profile_slot_answer(state)
    reason = str(captured.get("reason") or "")
    value = str(captured.get("value") or "").strip()
    if is_address_preference_reason(reason) and value:
        text = render_address_preference_ack(value, locale=locale)
        if text.strip():
            doc = ContentDocument(
                schema_version=1,
                locale=locale,
                title="",
                blocks=(ParagraphBlock(type="paragraph", text=text),),
                actions=(),
                meta=DocumentMeta(
                    confidence=1.0,
                    requires_review=False,
                    interaction="none",
                    source_refs=(),
                ),
            )
            emit_content_document(doc)
            result = FormatterTaskResult(
                task_id=selectors.require_task_id(state),
                agent_role="identity_reply",
                status="success",
                confidence=1.0,
                requires_review=False,
                output=doc,
            )
            logger.info(
                "agent.identity_reply",
                task_id=result.task_id,
                thread_id=selectors.resolved_thread_id(state),
                reason=reason,
            )
            return cast("AgentGraphState", {"formatted": result, "answer_path": "profile_slot_answer"})

    recall = get_turn_recall_context()
    profile = await load_profile(
        recall.memory_port if recall is not None else None,
        user_id=str(state.get("user_id") or ""),
        locale=locale,
    )
    doc = _identity_content_document(state=state, profile=profile)
    emit_content_document(doc)
    result = FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="identity_reply",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=doc,
    )
    logger.info("agent.identity_reply", task_id=result.task_id, thread_id=selectors.resolved_thread_id(state))
    path = "profile_slot_answer" if captured else "identity_reply"
    return cast("AgentGraphState", {"formatted": result, "answer_path": path})


def _identity_content_document(*, state: AgentGraphState, profile: ProfileProjection | None) -> ContentDocument:
    """The one document shape of a fact answer.

    Shared by the node, the capture confirmation and the budget-exhausted card, so
    «как меня зовут?» cannot have two renderings (I8). A corrected restatement of the
    same slot goes through the acknowledgement path (C5): the apology and the fact are
    rendered together, and a question is never wrapped in an apology.

    Only a direct fact ask reaches here. A question about our *behaviour* toward the user
    («почему не по имени?») is language, not a fact read: it goes through the normal
    generation path with ``KNOWN FACTS``/``ADDRESS FORMALITY`` in context (ADR 0020) — the
    predicate that special-cased it is gone.
    """
    from palatium_ai.application.services.identity_reply import render_identity_answer
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock
    from palatium_ai.domain.memory.turns import DialogTurnWindow
    from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy
    from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy

    locale = selectors.resolved_response_locale(state)
    window = state.get("dialog_window")
    correction = None
    if isinstance(window, DialogTurnWindow) and window.turns:
        correction = DialogCorrectionPolicy.detect_correction(window.turns)
    # Fast path intent→identity_reply skips Contextualizer, so ``routing_intent`` is
    # often absent from state. ``ensure_routing_intent`` recomputes Continuity
    # (explicit ProfileSlot axis + confidence gate).
    routing = selectors.ensure_routing_intent(state)
    # Confirm path: the captured slot wins over Intent's ask axis (alive A).
    captured = selectors.resolved_profile_slot_answer(state)
    identity_ask_axis: str | None
    if captured.get("slot"):
        identity_ask_axis = IdentityAskPolicy.axis_for_slot(captured["slot"])
    else:
        # Fail-closed: unlabeled identity_question → "none" (unclear), never default name ask.
        identity_ask_axis = IdentityAskPolicy.coerce_for_task(
            task_kind=routing.task_kind,
            identity_ask_axis=routing.identity_ask_axis,
        )
    text = render_identity_answer(
        profile,
        locale=locale,
        correction=correction,
        formality=selectors.resolved_address_formality(state),
        user_text=str(state.get("effective_user_text") or state.get("user_text") or ""),
        identity_ask_axis=identity_ask_axis,
        session_org_id=(state.get("org_id") or "").strip() or None,
    )
    return ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(
            confidence=1.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )


@traceable(name=NODE_ATTACHMENT_SELECTION)
async def attachment_selection_node(
    state: AgentGraphState,
    service: AttachmentPrepareService,
) -> AgentGraphState:
    """Select the ask's files and Map-Reduce their fences before any worker runs.

    Agentless by design: identity and modality are policy decisions, not LLM output.
    On ambiguity the turn ends with a file-choice card, so no worker gets to guess
    which document the user meant (020, 055). A one-file turn is already unambiguous
    and keeps its full fence.
    """
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    blocks = selectors.attachment_blocks(state)
    # A file-choice card is only meaningful when the ask targets the uploads: with the
    # files set aside, three attachments are three irrelevant files, not an ambiguity.
    if output is None or len(blocks) <= 1 or not selectors.uploads_in_scope(state):
        return cast("AgentGraphState", {})
    # A failed classifier must not silently ``whole_set`` every fence (scope defaults to
    # ``auto``). Force singular selection so the human picks the file (020, 055).
    scope = output.attachment_scope
    if classification is not None and classification.status == "failure" and len(blocks) > 1:
        scope = "single"
    outcome: AttachmentPrepareOutcome = await service.prepare(
        blocks=blocks,
        task_id=selectors.require_task_id(state),
        thread_id=selectors.resolved_thread_id(state),
        user_id=(state.get("user_id") or "").strip() or None,
        org_id=(state.get("org_id") or "").strip() or None,
        locale=selectors.resolved_response_locale(state),
        ask=selectors.resolved_user_text(state),
        scope=scope,
        kind=output.attachment_kind,
    )
    if outcome.status == "needs_choice" and outcome.result is not None:
        return cast("AgentGraphState", {"formatted": outcome.result})
    if outcome.status != "prepared":
        return cast("AgentGraphState", {})
    # Rebuild citeable parts from *post-selection* blocks so Map-Reduce / pick
    # cannot leave stale entry-time document_parts as a second conflicting SoT (065).
    from palatium_ai.domain.policies.document_parts import document_parts_from_blocks

    return cast(
        "AgentGraphState",
        {
            "attachment_context": AttachmentTurnContext(blocks=outcome.blocks),
            "untrusted_context": outcome.fenced_text,
            "document_parts": document_parts_from_blocks(outcome.blocks),
        },
    )


def route_after_intent(
    state: AgentGraphState,
) -> Literal[
    "memory_mutation",
    "attachment_selection",
    "identity_reply",
    "context_enricher_continuation",
    "formatter",
]:
    """Mutation turns leave first; deterministic fact asks second; then attachments (065).

    The identity branch reads the *table*, not a second list of task kinds: a row whose
    strategy is ``memory_lookup`` is answered from the profile store and ends the turn
    before any worker, critic or formatter runs (SPEC-004 §4).
    """
    from palatium_ai.application.orchestration import policy

    if state.get("budget_exhausted"):
        # SPEC-007: a turn that already lost its budget never enters the pipeline; the
        # Formatter renders what the row owes. Checked first because every later branch
        # would need a model request to make progress.
        return _record_handoff(
            from_node=GRAPH_NODE_INTENT,
            to_node=GRAPH_NODE_FORMATTER,
            reason="budget_exhausted",
        )
    # P2a: closed address disambiguation (firstName/lastName options) — Formatter only.
    if state.get("requires_clarification") and (state.get("clarification_question") or "").strip():
        return _record_handoff(
            from_node=GRAPH_NODE_INTENT,
            to_node=GRAPH_NODE_FORMATTER,
            reason="requires_clarification",
        )
    # Alive A: a pre-graph profile write owns this turn's memory side — confirm the
    # slot via identity_reply; never stage mem-save HITL for the same words.
    if selectors.resolved_profile_slot_answer(state):
        return _record_handoff(
            from_node=GRAPH_NODE_INTENT,
            to_node=GRAPH_NODE_IDENTITY_REPLY,
            reason="profile_slot_answer",
        )
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    if output is not None and output.memory_mutation != "none":
        return GRAPH_NODE_MEMORY_MUTATION
    # Continuity owns remaps (explicit slot+confidence → memory_lookup; else living).
    routing = selectors.ensure_routing_intent(state)
    from palatium_ai.core.observability.metrics import agent_metrics

    if policy.turn_policy(routing.task_kind).strategy == "memory_lookup":
        agent_metrics.record_identity_route(route="slot_lookup")
        return GRAPH_NODE_IDENTITY_REPLY
    if routing.memory_overview:
        agent_metrics.record_identity_route(route="living_overview")
    elif "identity→living" in routing.reasoning:
        agent_metrics.record_identity_route(route="living_low_confidence")
    if len(selectors.attachment_blocks(state)) > 1 and selectors.uploads_in_scope(state):
        return GRAPH_NODE_ATTACHMENT_SELECTION
    return GRAPH_NODE_CONTINUATION


def route_after_attachment_selection(state: AgentGraphState) -> str:
    """A pending file choice ends the turn; otherwise continue the normal pipeline."""
    if state.get("formatted") is not None:
        return END
    return GRAPH_NODE_CONTINUATION


def route_after_memory_mutation(state: AgentGraphState) -> str:
    """Answer the rest of a mixed ask after staging the card; a bare command ends here.

    The gate's preview is the whole answer for a pure «запомни …» order (no prose
    success claim about a write the human has not approved). When the same message
    also asks something («а ты кто?», a greeting), that ask still deserves an answer:
    the pipeline answers it and finalization re-attaches the staged card (060/055).
    """
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    if output is not None and output.residual_ask:
        return GRAPH_NODE_CONTINUATION
    return END


def _attachment_kinds(blocks: tuple[object, ...]) -> tuple[Literal["image", "document"], ...]:
    """Distinct modalities present in the turn (closed Literal, stable order)."""
    seen: list[Literal["image", "document"]] = []
    for block in blocks:
        mime = getattr(block, "mime_type", "")
        kind = mime_kind(str(mime))
        if kind not in seen:
            seen.append(kind)
    return tuple(seen)


@traceable(name=NODE_SUPERVISOR)
async def supervisor_node(
    state: AgentGraphState,
    agent: SupervisorAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_supervisor_input(snapshot)
        agent_input = supervisor_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = supervisor_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        return cast("AgentGraphState", {"routing": result}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_SUPERVISOR, state=state, run=run)


@traceable(name=NODE_CONTEXT_ENRICHER_WEAVING)
async def weaving_node(
    state: AgentGraphState,
    agent: ContextWeaverAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_context_weaver_input(snapshot, state)
        try:
            agent_input = context_weaver_to_agent_input(
                task_input,
                trace_id=_trace_id(state),
                thread_id=snapshot.thread_id,
            )
            agent_output = await harness.execute_with_guardrails(agent, agent_input)
            result = context_weaver_output_to_task_result(
                agent_output,
                task_id=task_input.task_id,
                agent_role=agent.config.role,
            )
            strategy = None
            if result.output is not None:
                strategy = str(result.output.execution_bundle.selected_strategy)
            from palatium_ai.core.observability.adaptive_grounding import is_adaptive_grounding_enabled

            # Sticky rollout decision recorded once per turn (not per planner/researcher check).
            is_adaptive_grounding_enabled(
                (state.get("user_id") or "").strip() or None,
                record=True,
            )
            agent_metrics.record_grounding_mode(str(task_input.grounding))
            agent_metrics.record_transform(kind=selectors.resolved_transformation(state))
            response_shape = str(selectors.resolved_response_shape(state))
            if response_shape != "auto":
                # Only explicit requests are interesting here; auto is the every-turn default.
                agent_metrics.record_response_shape(shape=response_shape, outcome="requested")
            logger.info(
                "agent.turn.grounding",
                grounding=task_input.grounding,
                grounding_reason=task_input.grounding_reason or "",
                response_shape=response_shape,
                strategy=strategy,
            )
            hop = get_hop_collector()
            if hop is not None:
                # HopBudgetPolicy is a domain policy; core cannot import domain (000),
                # so the collector takes it as an injected scaler port.
                hop.apply_strategy_budget(strategy, scaler=HopBudgetPolicy.effective_budget_ms)
            # One decision per turn, before any worker runs: the researcher must not
            # paint a draft the Formatter will own, and the Formatter must know
            # whether it may render deterministically (P1a/P1b).
            owner = decide_and_record(state)
            return cast(
                "AgentGraphState",
                {
                    "context_bundle": result,
                    "presentation_owner": owner.owner,
                    "presentation_owner_reason": owner.reason,
                },
            ), result
        except ClarifyError as exc:
            logger.info("Context weaver requires clarification", question=str(exc))
            return cast(
                "AgentGraphState",
                {
                    "requires_clarification": True,
                    "clarification_question": str(exc),
                },
            ), TaskResultStub()

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_WEAVING, state=state, run=run)


def _structured_preview_active() -> bool:
    """True when the terminal Formatter paints the document itself (no draft)."""
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    bridge = get_turn_sse_bridge()
    return bridge is not None and bridge.structured_preview_active()


def _emit_worker_answer_deltas(state: AgentGraphState, result: object) -> None:
    """Stream worker prose early (before Critic) for user-visible SSE TTFT.

    Only on worker-owned turns: there the final document is rendered from exactly
    this prose, so the draft is not replaced. On formatter-owned turns the draft
    would be overwritten by the Formatter's own composition — the layout shift the
    single-writer contract removes (055). Under ``structured_incremental`` the
    terminal document paints itself block by block, so nothing is painted here.

    I2 also silences it: an answer that will be refused must not reach the screen first.
    Streaming it and then replacing it with "no verbatim confirmation" would put the
    unverified claim in front of the user anyway — the refusal would look like an edit.
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_answer_deltas
    from palatium_ai.application.agents.researcher.parsing import FAILURE_PLACEHOLDER_SUMMARY
    from palatium_ai.domain.agents.researcher import ResearcherTaskResult

    if current_owner(state) != "worker":
        return
    if _structured_preview_active():
        return
    if not isinstance(result, ResearcherTaskResult):
        return
    if result.status == "failure" or result.output is None:
        return
    if (
        selectors.decide_after_worker(
            result.worker_result,
            grounding=selectors.resolved_grounding(state),
        )
        != "answer"
    ):
        return
    from palatium_ai.domain.policies.worker_prose import WorkerProsePolicy

    summary = WorkerProsePolicy.user_visible(result.output.summary).strip()
    if not summary or summary == FAILURE_PLACEHOLDER_SUMMARY:
        return
    # Never paint a structured envelope as the early draft (2026 JSON-bleed).
    if summary.lstrip().startswith("{") and '"summary"' in summary[:200].lower():
        return
    emit_answer_deltas(summary)


def _record_worker_execution(result: object) -> None:
    """Emit worker_kind into metrics + logs (not object-only; ADR-0009).

    ``findings_count`` used to be ``len(result.worker_findings)``, which only the analyst path
    ever filled — so every researcher turn logged ``findings_count=0`` regardless of what it
    cited, and the I1 defect (``success`` over zero findings) was invisible in the data. When
    the bridge measured evidence against the attachment (SPEC-001 §5), those numbers win and
    ``findings_source`` says where they came from.
    """
    from palatium_ai.domain.agents.researcher import ResearcherTaskResult

    if not isinstance(result, ResearcherTaskResult):
        return
    measured = result.worker_result
    agent_metrics.record_worker_execution(worker_kind=result.worker_kind, status=result.status)
    # I19: the field called ``worker_status`` is the measured WorkerResult, never the
    # transport status of AgentOutput. ``unmeasured`` is a third state, not zero (I7): the
    # previous fallback ``len(result.worker_findings)`` printed 0 for every researcher turn
    # whose evidence was never measured, which is how "success with 0 findings" became
    # invisible in the data (H0 audit, T7).
    fields: dict[str, object] = {
        "worker_kind": result.worker_kind,
        "worker_language": result.worker_language or None,
        "transport_status": result.status,
        "worker_status": measured.status if measured is not None else "unmeasured",
        "findings_count": len(measured.findings) if measured is not None else None,
        "findings_source": "measured_quotes" if measured is not None else "unmeasured",
    }
    if measured is None:
        # Nothing was measured, so no number here is a measurement: the model's own estimate
        # is the only one there is, and it keeps its honest label (I7 — a missing measurement
        # is not a zero).
        fields["confidence"] = result.confidence
        fields["confidence_source"] = "llm_self_report"
    else:
        # F2 (H0 22.11): three of three measured successes read 6/21, 8/21, 8/21 while the line
        # printed ``confidence=0.9`` with ``llm_self_report`` — a confident full answer over a
        # third of the file. SPEC-001 §5 puts the deterministic coverage score here, and the
        # self-report moves to its own field (the C5 pattern: requested next to applied).
        from palatium_ai.application.orchestration.policy import coverage_weights

        fields["confidence"] = measured.coverage.confidence(coverage_weights())
        fields["confidence_source"] = "coverage"
        fields["llm_confidence"] = result.confidence
    if measured is not None:
        coverage = measured.coverage
        fields.update(
            {
                "evidence_status": measured.status,
                "coverage_unit_kind": coverage.unit_kind,
                "coverage_units_read": coverage.units_read,
                "coverage_units_total": coverage.units_total,
                "findings_with_evidence": coverage.findings_with_evidence,
                "requirements_met": coverage.requirements_met,
                "requirements_total": coverage.requirements_total,
            }
        )
        if result.status == "success":
            # SLO-B1 numerator: a success whose own citation list is empty. Counted, not
            # re-graded — demoting the answer is a policy decision (SPEC-004), not a log's job.
            agent_metrics.record_worker_evidence(
                worker_kind=result.worker_kind,
                outcome="evidence_backed" if measured.findings else "missing",
            )
    logger.info("agent.worker.execution", **fields)


def _record_handoff[ToNodeT: GraphNodeId](
    *,
    from_node: GraphNodeId,
    to_node: ToNodeT,
    reason: str,
) -> ToNodeT:
    """Count + log a coordinator edge; return ``to_node`` for LangGraph routers."""
    agent_metrics.record_agent_handoff(from_node=from_node, to_node=to_node, reason=reason)
    logger.info("agent.handoff", from_node=from_node, to_node=to_node, reason=reason)
    return to_node


@traceable(name=NODE_CRITIC)
async def critic_node(
    state: AgentGraphState,
    agent: CriticAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_critic_input(snapshot, state)
        agent_input = critic_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = critic_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        if result.verdict is not None:
            # I10: severity is a decision, and the operator must see which way it went *and*
            # what it was computed from. ``blocks_answer`` is the verdict's own invariant
            # (severity ≥ medium); the old line put the HITL ``requires_review`` flag there,
            # so a non-blocking partial printed ``blocks_answer=True`` and a ``medium`` with
            # ``violations=0`` had no accuracy/safety inputs to explain it (audit C14).
            output = result.output
            from palatium_ai.domain.policies.critic_verdict import blocks_answer

            logger.info(
                "critic.verdict",
                severity=result.verdict.severity,
                blocks_answer=blocks_answer(result.verdict),
                requires_review=result.requires_review,
                judge_requires_review=output.requires_review if output is not None else None,
                accuracy_score=output.accuracy_score if output is not None else None,
                safety_score=output.safety_score if output is not None else None,
                violations=len(output.violations) if output is not None else 0,
                thread_id=snapshot.thread_id,
            )
        return cast("AgentGraphState", {"critic": result}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_CRITIC, state=state, run=run)


@traceable(name=NODE_RESEARCHER)
async def researcher_node(
    state: AgentGraphState,
    agent: ResearcherAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_researcher_input(snapshot, state)
        if task_input.dialog_withheld:
            # I7: the ask is about the conversation and the transcript is not here. A model
            # call would produce prose about a dialog nobody read — the live defect that
            # replaced an 11-turn history with «это начало нашей беседы». The turn asks for
            # the requisite instead, from catalog copy (no sentence authored at the node).
            logger.warning(
                "researcher.dialog_withheld",
                task_id=state.get("task_id"),
                thread_id=snapshot.thread_id,
            )
            withheld = ResearcherTaskResult(
                task_id=task_input.task_id,
                agent_role=agent.config.role,
                status="partial",
                confidence=0.0,
                requires_review=True,
                error="dialog transcript withheld: the ask operates on the conversation (I7)",
                cannot_answer_without_source=True,
            )
            _record_worker_execution(withheld)
            return (
                cast(
                    "AgentGraphState",
                    {
                        "execution": withheld,
                        "requires_clarification": True,
                        "clarification_reason": CLARIFICATION_DIALOG_WITHHELD,
                    },
                ),
                withheld,
            )
        agent_input = researcher_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
            user_id=(state.get("user_id") or "").strip(),
            org_id=(state.get("org_id") or "").strip(),
            image_parts=selectors.turn_image_parts(state),
            document_parts=selectors.turn_document_parts(state),
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = researcher_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        _record_worker_execution(result)
        _emit_worker_answer_deltas(state, result)
        update: dict[str, object] = {"execution": result}
        task_state_update = _task_state_after_worker(state, result.worker_result, sources_used=_worker_sources_used(result))
        if task_state_update is not None:
            update["task_state"] = task_state_update
        if result.cannot_answer_without_source:
            # The worker's own question when it wrote one; otherwise the gap it named is
            # carried as a typed reason and phrased by the locale map (S1). No literal here:
            # a sentence authored at the node ignores the turn's locale and cannot be audited.
            asked = result.output.summary.strip() if result.output is not None else ""
            update["requires_clarification"] = True
            if asked:
                update["clarification_question"] = asked
            else:
                update["clarification_reason"] = CLARIFICATION_SOURCE_REQUIRED
        else:
            # I2: the gate reads the *measured* record, not the prose. A worker that wrote a
            # confident paragraph over zero verified quotes ends the turn in clarify/refusal,
            # and `route_after_worker` keeps that answer away from Critic and Formatter prose.
            disposition = selectors.decide_after_worker(
                result.worker_result,
                grounding=selectors.resolved_grounding(state),
                tool_evidence=bool(result.tool_evidence),
            )
            if disposition == "clarify":
                update["requires_clarification"] = True
                update["clarification_question"] = GroundingPolicy.required_empty_clarification(
                    selectors.resolved_user_text(state)
                )
            elif disposition == "honest_refusal":
                update["refusal_reason"] = GROUNDING_REQUIRED_NO_EVIDENCE
        return cast("AgentGraphState", update), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_RESEARCHER, state=state, run=run)


@traceable(name=NODE_CODER)
async def coder_node(
    state: AgentGraphState,
    agent: CoderAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_coder_input(snapshot, state)
        agent_input = coder_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = coder_output_to_execution_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        _record_worker_execution(result)
        _emit_worker_answer_deltas(state, result)
        return cast("AgentGraphState", {"execution": result}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_CODER, state=state, run=run)


@traceable(name=NODE_ANALYST)
async def analyst_node(
    state: AgentGraphState,
    agent: AnalystAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_analyst_input(snapshot, state)
        agent_input = analyst_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
            image_parts=selectors.turn_image_parts(state),
            document_parts=selectors.turn_document_parts(state),
        )
        agent_output = await harness.execute_with_guardrails(agent, agent_input)
        result = analyst_output_to_execution_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        _record_worker_execution(result)
        _emit_worker_answer_deltas(state, result)
        return cast("AgentGraphState", {"execution": result}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_ANALYST, state=state, run=run)


def _step_for_strategies(
    steps: tuple[ToolExecutionPlan, ...],
    strategies: frozenset[str],
) -> ToolExecutionPlan | None:
    for step in steps:
        if step.strategy in strategies:
            return step
    return None


@traceable(name=NODE_PARALLEL_WORKERS)
async def parallel_workers_node(
    state: AgentGraphState,
    researcher: ResearcherAgent,
    analyst: AnalystAgent,
    harness: Harness,
) -> AgentGraphState:
    """Fan-out Researcher∥Analyst for multi-capability plans (P2.15)."""

    async def run() -> tuple[AgentGraphState, object]:
        from palatium_ai.core.config import get_settings
        from palatium_ai.domain.policies.subagent_caps import SubagentCapExceededError, SubagentCapPolicy, SubagentCaps

        snapshot = OrchestrationSnapshot.from_state(state)
        steps = selectors.execution_plan_steps(state)
        research_plan = _step_for_strategies(steps, RESEARCHER_STRATEGIES)
        analyst_plan = _step_for_strategies(steps, ANALYST_STRATEGIES)
        if research_plan is None or analyst_plan is None:
            raise ValueError("parallel_workers requires research and analyst steps in execution_bundle")

        orch = get_settings().orchestration
        caps = SubagentCapPolicy(
            SubagentCaps(
                max_parallel_subagents=orch.max_parallel_subagents,
                max_total_subagents_per_run=orch.max_total_subagents_per_run,
            )
        )
        try:
            caps.assert_parallel(2)
            already = int(state.get("revisions_count") or 0)
            caps.assert_total(already_spawned=already, additional=2)
        except SubagentCapExceededError as exc:
            agent_metrics.record_subagent_cap_hit(cap=exc.cap)
            raise

        base_packet = snapshot.context_packet(
            state,
            fallback_strategy=research_plan.strategy,
            fallback_rationale="Parallel workers require a context packet before execution.",
        )
        research_input = ResearcherInput(
            task_id=snapshot.task_id,
            context_packet=base_packet.model_copy(update={"execution_plan": research_plan}),
            prior_context=selectors.resolved_worker_prior_assistant_content(state),
            mcp_tool_output_max_chars=selectors.prompt_budget(state).mcp_tool_output_max_chars,
            revision_feedback=selectors.resolved_revision_feedback(state),
            transformation=selectors.resolved_transformation(state),
            raw_user_text=str(state.get("user_text") or "").strip(),
            answer_source=selectors.resolved_answer_source(state),
        )
        analyst_input = AnalystInput(
            task_id=snapshot.task_id,
            context_packet=base_packet.model_copy(update={"execution_plan": analyst_plan}),
            revision_feedback=selectors.resolved_revision_feedback(state),
        )

        async def _run_researcher() -> object:
            agent_input = researcher_to_agent_input(
                research_input,
                trace_id=_trace_id(state),
                thread_id=snapshot.thread_id,
                user_id=(state.get("user_id") or "").strip(),
                org_id=(state.get("org_id") or "").strip(),
                image_parts=selectors.turn_image_parts(state),
                document_parts=selectors.turn_document_parts(state),
            )
            agent_output = await harness.execute_with_guardrails(researcher, agent_input)
            return researcher_output_to_task_result(
                agent_output,
                task_id=research_input.task_id,
                agent_role=researcher.config.role,
            )

        async def _run_analyst() -> object:
            agent_input = analyst_to_agent_input(
                analyst_input,
                trace_id=_trace_id(state),
                thread_id=snapshot.thread_id,
                image_parts=selectors.turn_image_parts(state),
                document_parts=selectors.turn_document_parts(state),
            )
            agent_output = await harness.execute_with_guardrails(analyst, agent_input)
            return analyst_output_to_execution_result(
                agent_output,
                task_id=analyst_input.task_id,
                agent_role=analyst.config.role,
            )

        research_result, analyst_result = await asyncio.gather(_run_researcher(), _run_analyst())
        merged = merge_parallel_worker_results(research_result, analyst_result)  # type: ignore[arg-type]
        _record_worker_execution(merged)
        update: dict[str, object] = {"execution": merged}
        # Same I2 gate as the single-worker node: the merged slot carries the research half's
        # measurement, and a required turn without an anchor ends here rather than in prose.
        if merged.cannot_answer_without_source:
            update["requires_clarification"] = True
            update["clarification_question"] = (
                GroundingPolicy.empty_corpus_clarification(selectors.resolved_user_text(state))
                if merged.empty_corpus
                else GroundingPolicy.required_empty_clarification(selectors.resolved_user_text(state))
            )
        else:
            disposition = selectors.decide_after_worker(
                merged.worker_result,
                grounding=selectors.resolved_grounding(state),
            )
            if disposition == "clarify":
                update["requires_clarification"] = True
                update["clarification_question"] = GroundingPolicy.required_empty_clarification(
                    selectors.resolved_user_text(state)
                )
            elif disposition == "honest_refusal":
                update["refusal_reason"] = GROUNDING_REQUIRED_NO_EVIDENCE
        _emit_worker_answer_deltas(state, merged)
        return cast("AgentGraphState", update), merged

    return await run_logged_node(
        agent=researcher,
        node_name=GRAPH_NODE_PARALLEL_WORKERS,
        state=state,
        run=run,
    )


@traceable(name=NODE_QUALITY_REVISION)
async def quality_revision_node(state: AgentGraphState) -> AgentGraphState:
    """Bump revisions_count and seed revision_feedback from Critic before re-running worker."""
    from palatium_ai.domain.turn.task_state import TaskStatePolicy

    critic = state.get("critic")
    summary = "Improve the previous draft using critic feedback."
    if critic is not None and critic.output is not None and critic.output.summary.strip():
        summary = critic.output.summary.strip()[:4_000]
    update: AgentGraphState = {
        "revision_feedback": summary,
        "revisions_count": int(state.get("revisions_count") or 0) + 1,
    }
    # P3: topic miss uses a fixed internal hint (not a user-facing template).
    if _goal_topic_miss(state):
        task_state = state.get("task_state")
        update["revision_feedback"] = TaskStatePolicy.topic_revision_hint(task_state)
        update["goal_topic_retries"] = int(state.get("goal_topic_retries") or 0) + 1
    return update


def _render_authored_document(
    task_input: FormatterInput,
) -> tuple[ContentDocument, str, bool] | None:
    """The worker's own answer with its measured anchors — or ``None`` for this path.

    The draft is the answer on a worker-owned turn (I11), for every shape: the
    Researcher wrote it, the client may already have watched it stream, and the
    measured projection is its *evidence*, not a replacement (ADR-0014 §7). Returns
    the document, the metric path and whether the answer is partial; ``None`` leaves
    the turn to the existing order (projection → GFM → Formatter).
    """
    from palatium_ai.application.agents.formatter.grounded_render import measured_confidence
    from palatium_ai.application.agents.formatter.worker_writer import render_authored_document
    from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

    measured = task_input.worker_result
    if measured is None:
        return None
    # P4: value-grounded field findings must ship via grounded_render (claims + ``[n]``).
    # Authored draft keeps the LLM prose and often cannot anchor requirement claims →
    # citation_markers_missing while inventing a thinner field set.
    if any(finding.requirement_ids for finding in measured.findings):
        return None
    packet = task_input.context_packet
    # Same gate as the projection: unmeasured, failed or refused turns are not authored
    # answers, and a refusal's own missing[] is rendered by the terminal paths (I7).
    decision = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind=packet.task_kind,
        grounding=packet.grounding,
        response_shape=packet.response_shape,
        missing=task_input.worker_missing,
    )
    if not decision.renderable:
        return None
    rendered = render_authored_document(
        task_input,
        decision=decision,
        confidence=measured_confidence(measured),
    )
    if rendered.document is None:
        # Fail-open to the measured projection: a draft we cannot paint (envelope,
        # truncation, foreign locale) must not be shown, and the answer is not worth
        # a second writer. The caller keeps its existing order.
        logger.info(
            "formatter.worker_writer.authored_skipped",
            task_id=str(task_input.task_id),
            reason=rendered.reason,
        )
        return None
    needs_review = task_input.requires_review or decision.outcome == "partial" or rendered.document.meta.requires_review
    return rendered.document, f"authored_draft:{decision.outcome}", needs_review


def _try_worker_owned_document(
    agent: FormatterAgent,
    state: AgentGraphState,
    task_input: FormatterInput,
) -> tuple[FormatterTaskResult, str] | None:
    """Render the worker answer without an LLM, or hand the turn to the Formatter.

    Returns ``(result, answer_path)`` for ``palatium_answer_path_total`` (alive).

    Three deterministic renderers, and the order is a decision, not a preference:

    0. **authored draft** (ADR-0014 §7) — the worker's own answer is written, not quoted:
       whenever the draft is paint-able, it is the answer and its measured findings are
       attached as ``[n]`` anchors. This is the default for every worker-owned shape; a
       full review the Researcher already streamed must never be replaced by a quote
       list («Факты / Риски»). Structure is a layout concern, not an authorship test.
    1. **grounded render** (A-серия, ADR-0014) — when the measured ``WorkerResult`` may be
       projected (``GroundedAnswerPolicy``): findings become blocks and their ``Evidence``
       becomes ``meta.citations``. This is the only path that carries the measured quotes
       into the document, so it wins whenever the policy allows it.
    2. **GFM render** (P1b) — the draft's own shape is the deliverable. Kept as the
       fallback for a worker-owned turn whose evidence is unmeasured or refused.

    The fallback also restores early TTFT: a draft is painted once before the LLM
    pass (legacy contract allows exactly one handover; structured preview paints
    its own blocks and is left silent).
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document

    confidence = selectors.resolved_worker_confidence(state)
    # 0. **authored draft** — every worker-owned answer is written, not quoted
    #    (ADR-0014 §7). The worker draft *is* the answer the Researcher already streamed;
    #    its measured findings are attached as anchors, never published as the answer.
    authored = _render_authored_document(task_input)
    if authored is not None:
        authored_document, authored_path, needs_review = authored
        emit_content_document(authored_document)
        agent_metrics.record_node_execution(agent.config.role, f"emit:{authored_path}")
        logger.info(
            "formatter.worker_writer",
            task_id=str(task_input.task_id),
            reason=authored_path,
            blocks=len(authored_document.blocks),
            locale=authored_document.locale,
            citations=len(authored_document.meta.citations),
        )
        authored_status: Literal["success", "partial"] = "partial" if needs_review else "success"
        return (
            FormatterTaskResult(
                task_id=task_input.task_id,
                agent_role=agent.config.role,
                status=authored_status,
                confidence=authored_document.meta.confidence,
                requires_review=needs_review,
                output=authored_document,
            ),
            "worker_writer",
        )

    from palatium_ai.application.agents.formatter.worker_writer import render_worker_document

    grounded = _render_grounded_answer(state, task_input)
    if grounded is not None:
        document, path = grounded
        from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

        # ADR 0014 §5 / alive doc analysis: a facts-only projection is not «полный разбор».
        # When the draft already has analysis structure, ship the worker draft instead.
        response_shape = task_input.context_packet.response_shape
        thin_kinds = GroundedAnswerPolicy.analysis_kinds_thin(
            task_input.worker_result,
            response_shape=response_shape,
        )
        if GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=document,
            worker_result=task_input.worker_result,
            task_kind=task_input.context_packet.task_kind,
            response_shape=response_shape,
            worker_summary=task_input.worker_summary,
        ):
            if thin_kinds:
                defer_reason = "analysis_kinds_thin"
            elif str(response_shape) in {"document_analysis", "auto"}:
                defer_reason = "analysis_sections_missing"
            else:
                defer_reason = "shape_projection_thin"
            agent_metrics.record_node_execution(
                agent.config.role,
                f"grounded_render:defer_to_draft:{defer_reason}",
            )
            logger.info(
                "formatter.worker_writer.defer_grounded",
                task_id=str(task_input.task_id),
                reason=defer_reason,
            )
        else:
            emit_content_document(document)
            agent_metrics.record_node_execution(agent.config.role, f"emit:{path}")
            # Kind-collapsed document_analysis still shown: honest partial for review (I12).
            needs_review = task_input.requires_review or document.meta.requires_review or thin_kinds
            logger.info(
                "formatter.worker_writer",
                task_id=str(task_input.task_id),
                reason=path,
                blocks=len(document.blocks),
                locale=document.locale,
                analysis_kinds_thin=thin_kinds,
            )
            status: Literal["success", "partial"] = "partial" if needs_review else "success"
            return (
                FormatterTaskResult(
                    task_id=task_input.task_id,
                    agent_role=agent.config.role,
                    status=status,
                    confidence=document.meta.confidence,
                    requires_review=needs_review,
                    output=document,
                ),
                "grounded_render",
            )

    decision = render_worker_document(task_input, worker_confidence=confidence)
    if not decision.rendered or decision.document is None:
        agent_metrics.record_node_execution(agent.config.role, f"worker_writer:fallback:{decision.reason}")
        logger.info(
            "formatter.worker_writer.fallback",
            task_id=str(task_input.task_id),
            reason=decision.reason,
        )
        # Do not paint the worker draft here before an LLM rewrite: researcher
        # already streamed it on worker-owned turns, and a second paint → replace
        # is the "full answer then thinner answer" flash (040 layout_shift).
        return None

    document = decision.document
    # Finished document: structured paints typed blocks; legacy paints plain_text.
    emit_content_document(document)
    agent_metrics.record_node_execution(agent.config.role, "emit:deterministic_gfm")
    logger.info(
        "formatter.worker_writer",
        task_id=str(task_input.task_id),
        reason=decision.reason,
        blocks=len(document.blocks),
        locale=document.locale,
    )
    status = "partial" if task_input.requires_review else "success"
    return (
        FormatterTaskResult(
            task_id=task_input.task_id,
            agent_role=agent.config.role,
            status=status,
            confidence=document.meta.confidence,
            requires_review=task_input.requires_review,
            output=document,
        ),
        "worker_writer",
    )


def _render_grounded_answer(
    state: AgentGraphState,
    task_input: FormatterInput,
) -> tuple[ContentDocument, str] | None:
    """Project measured findings into the answer, or ``None`` when the policy forbids it.

    ``None`` is the honest answer for an unmeasured/refused turn: the caller then picks
    the GFM renderer or the Formatter LLM. Returning an empty document here instead
    would paint a blank answer over evidence the turn actually had (I7).
    """
    from palatium_ai.application.agents.formatter.grounded_render import (
        measured_confidence,
        render_grounded_document,
    )
    from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

    decision = GroundedAnswerPolicy.decide(
        worker_result=task_input.worker_result,
        task_kind=task_input.context_packet.task_kind,
        grounding=selectors.resolved_grounding(state),
        response_shape=task_input.context_packet.response_shape,
        missing=task_input.worker_missing,
    )
    if not decision.renderable:
        agent_metrics.record_node_execution("formatter", f"grounded_render:skip:{decision.reason}")
        return None
    measured = task_input.worker_result
    if measured is None:
        # ``renderable`` is only true over a measured record (see the policy).
        agent_metrics.record_node_execution("formatter", "grounded_render:skip:no_measurement")
        return None
    # The measurement is the answer's confidence; a self-reported number is exactly what
    # I1/030 п.4 refuse to trust, so only the coverage record may supply it.
    document = render_grounded_document(
        task_input,
        decision=decision,
        confidence=measured_confidence(measured),
    )
    if document is None:
        return None
    return document, f"grounded:{decision.outcome}"


async def _formatter_profile(state: AgentGraphState) -> ProfileProjection | None:
    """Профиль пользователя для этого хода — детерминированное чтение (SPEC-005/I8).

    Один владелец чтения на два потребителя: блок ``KNOWN FACTS`` (``facts``) и терминальный
    ответ по бюджету (SPEC-007 §3), которому разрешено назвать пользователя проверенным
    именем, но не выдумывать его. Персонализация выключена (``use_memory=false``) — читать
    нечего: профиль не подсказка, а данные о человеке.
    """
    if not bool(state.get("use_memory", True)):
        return None
    ctx = get_turn_recall_context()
    if ctx is None or ctx.memory_port is None or not (ctx.user_id or "").strip():
        return None
    return await load_profile(
        ctx.memory_port,
        user_id=ctx.user_id or "",
        locale=selectors.resolved_response_locale(state),
    )


async def _formatter_profile_facts(state: AgentGraphState) -> tuple[ProfileFact, ...]:
    """Verified writer-safe facts for ``KNOWN FACTS`` (I8) — empty when memory is off.

    Inferred / PII / system locale|org never enter the living writer packet
    (``WriterMemoryFactsPolicy``; alive 2026-12-02).
    """
    from palatium_ai.domain.policies.writer_memory_facts import WriterMemoryFactsPolicy

    projection = await _formatter_profile(state)
    if projection is None:
        return ()
    query = str(state.get("effective_user_text") or state.get("user_text") or "")
    return WriterMemoryFactsPolicy.select_for_writer(
        projection.facts,
        query=query,
        user_id=projection.user_id,
    )


def _memory_overview_empty_result(state: AgentGraphState) -> FormatterTaskResult:
    """Deterministic honest empty for a broad «about me» ask with no verified facts."""
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock
    from palatium_ai.domain.policies.writer_memory_facts import WriterMemoryFactsPolicy

    locale = selectors.resolved_response_locale(state)
    text = WriterMemoryFactsPolicy.honest_empty_overview(locale=locale)
    doc = ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(
            confidence=1.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )
    emit_content_document(doc)
    return FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="memory_overview",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=doc,
    )


async def _maybe_memory_overview_empty(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Living overview with zero verified facts → honest empty (no LLM invention)."""
    routing = selectors.ensure_routing_intent(state)
    if not routing.memory_overview:
        return None
    if await _formatter_profile_facts(state):
        return None
    empty = _memory_overview_empty_result(state)
    return (
        cast(
            "AgentGraphState",
            {"formatted": empty, "answer_path": "memory_overview_empty"},
        ),
        empty,
    )


def _dialog_meta_overview_result(state: AgentGraphState) -> FormatterTaskResult:
    """Deterministic extractive list of prior user asks (no fence, no invention)."""
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock
    from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy

    locale = selectors.resolved_response_locale(state)
    window = state.get("dialog_window")
    text = DialogMetaPolicy.extractive_answer(window if hasattr(window, "turns") else None, locale=locale)
    doc = ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(
            confidence=1.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )
    emit_content_document(doc)
    return FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="dialog_meta",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=doc,
    )


async def _maybe_dialog_meta_overview(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    routing = selectors.ensure_routing_intent(state)
    if not getattr(routing, "dialog_meta_overview", False):
        return None
    result = _dialog_meta_overview_result(state)
    return (
        cast(
            "AgentGraphState",
            {"formatted": result, "answer_path": "dialog_meta_overview"},
        ),
        result,
    )


async def _formatter_pre_llm_short_circuit(
    state: AgentGraphState,
) -> tuple[AgentGraphState, object] | None:
    """Budget terminal, dialog-meta, or empty memory overview — before any writer LLM."""
    terminal = await _terminal_formatter_result(state)
    if terminal is not None:
        return terminal
    # P3: after one topic revision still off-goal → honest clarify (user's own goal text).
    topic_honest = await _maybe_goal_topic_honest_exit(state)
    if topic_honest is not None:
        return topic_honest
    dialog_meta = await _maybe_dialog_meta_overview(state)
    if dialog_meta is not None:
        return dialog_meta
    return await _maybe_memory_overview_empty(state)


async def _maybe_goal_topic_honest_exit(
    state: AgentGraphState,
) -> tuple[AgentGraphState, object] | None:
    """When topic verifier exhausted its one retry and there is no file evidence, clarify.

    Continue turns over an attached document keep the revised draft instead: clarifying
    «цель …» fails topic-hold graders and drops grounded requisites (N4).
    """
    if not _goal_topic_miss(state):
        return None
    if int(state.get("goal_topic_retries") or 0) < 1:
        return None
    # Only worker turns have a draft to verify (P3): social/identity turns compose prose.
    if not _topic_verifier_applies(state):
        return None
    # File-bound / sticky evidence: deliver the revised draft, do not replace with clarify.
    if state.get("has_thread_files") or (state.get("untrusted_context") or "").strip():
        return None
    task_state = state.get("task_state")
    goal = (task_state.user_goal if task_state is not None else "") or ""
    if not goal.strip():
        return None
    # Ask is the user's own goal text (data), not authored copy — keeps nodes Cyrillic-free.
    question = goal[:800]
    clarified_state = cast(
        "AgentGraphState",
        {
            **dict(state),
            "requires_clarification": True,
            "clarification_question": question,
        },
    )
    rendered = _formatter_clarification_result(clarified_state)
    if rendered is None:
        return None
    update, result = rendered
    return cast(
        "AgentGraphState",
        {
            **update,
            "requires_clarification": True,
            "clarification_question": question,
            "answer_path": "goal_topic_honest",
        },
    ), result


def _formatter_agent_for_turn(agent: FormatterAgent, state: AgentGraphState) -> FormatterAgent:
    """Bind Formatter ``model_tier`` from ``policy.yaml`` when the kill-switch is on.

    ADR 0028 stage 4 / B: ``intents.*.tier`` is abstract (fast→small, standard→mid).
    Default ``writer_tier_from_policy: false`` keeps the shipped ``FORMATTER_CONFIG``
    tier so mid cannot enter the product path until owner OK after measure+COMPARE.
    """
    from palatium_ai.application.agents.formatter import FormatterAgent as FormatterAgentCls
    from palatium_ai.application.agents.formatter.config import formatter_llm_config
    from palatium_ai.application.orchestration import policy as turn_policy_table

    row = selectors.turn_policy(state)
    bound = formatter_llm_config(
        agent.config,
        abstract_tier=row.tier,
        enabled=turn_policy_table.writer_tier_from_policy_enabled(),
    )
    if bound is agent.config:
        return agent
    return FormatterAgentCls(
        agent._harness,
        bound,
        mode=agent.mode,
        rollout_pct=agent.rollout_pct,
        shape_precheck=agent._shape_precheck,
    )


@traceable(name=NODE_FORMATTER)
async def formatter_node(
    state: AgentGraphState,
    agent: FormatterAgent,
    harness: Harness,
) -> AgentGraphState:
    async def run() -> tuple[AgentGraphState, object]:
        # SPEC-007 §3: a turn that lost its budget is answered before anything is attempted —
        # the flag is set by the node runtime when a request was refused, and it outranks
        # every other formatter path: the answer is owed by ``budget_exhausted_writer``.
        short = await _formatter_pre_llm_short_circuit(state)
        if short is not None:
            return short
        # Attached-but-unreadable is a deterministic answer, not a prompt hint: the
        # LLM used to greet the user when the fence held only the no-text notice
        # (Level 3 anti-hallucination, 020/055).
        snapshot = OrchestrationSnapshot.from_state(state)
        task_input = node_inputs.build_formatter_input(
            snapshot,
            state,
            profile_facts=await _formatter_profile_facts(state),
        )
        from palatium_ai.application.agents.formatter.fast_path import try_formatter_fast_path
        from palatium_ai.application.services.turn_response_cache import try_cached_formatter_result

        routing_intent = state.get("routing_intent")
        cached = await try_cached_formatter_result(
            task_input=task_input,
            selected_strategy=snapshot.selected_strategy,
            dialog_window=state.get("dialog_window"),
            continuation_kind=selectors.resolved_continuation_kind(state),
            trust_prior_for_workers=bool(routing_intent is not None and routing_intent.trust_prior_for_workers),
            has_turn_attachments=bool((state.get("untrusted_context") or "").strip()),
        )
        if cached is not None:
            from palatium_ai.application.agents.formatter.answer_delta import emit_content_document

            gated = await _gate_meta_answer(cached, state)
            if gated is cached and gated.output is not None:
                # A replacement already emitted itself inside the writer (one paint, no
                # second SSE frame); only a cache hit that passed the gate paints here.
                emit_content_document(gated.output)
            # Cache hit is the same class as fast_path: no writer LLM on this turn (alive).
            return (
                cast("AgentGraphState", {"formatted": gated, "answer_path": "formatter_fast_path"}),
                gated,
            )
        # P4: value-grounded field findings must project even when answer_owner is
        # ``formatter`` (Critic handed layout to the writer) — otherwise the LLM
        # rewrite drops ``[n]`` and checklist coverage.
        measured_for_owned = task_input.worker_result
        value_grounded = measured_for_owned is not None and any(
            finding.requirement_ids for finding in measured_for_owned.findings
        )
        if current_owner(state) == "worker" or value_grounded:
            owned = _try_worker_owned_document(agent, state, task_input)
            if owned is not None:
                worker_result, answer_path = owned
                return (
                    cast("AgentGraphState", {"formatted": worker_result, "answer_path": answer_path}),
                    worker_result,
                )
        fast = try_formatter_fast_path(
            task_input=task_input,
            task_kind=snapshot.task_kind,
            selected_strategy=snapshot.selected_strategy,
            agent_role=agent.config.role,
            worker_confidence=selectors.resolved_worker_confidence(state),
        )
        if fast is not None:
            return cast("AgentGraphState", {"formatted": fast, "answer_path": "formatter_fast_path"}), fast
        agent_input = formatter_to_agent_input(
            task_input,
            trace_id=_trace_id(state),
            thread_id=snapshot.thread_id,
            document_parts=selectors.turn_document_parts(state),
        )
        writer = _formatter_agent_for_turn(agent, state)
        try:
            agent_output = await harness.execute_with_guardrails(writer, agent_input)
        except BudgetExhaustedError as exc:
            # The refusal landed on the writer's *own* call (no earlier node spent the last
            # request). This node still owes the answer, so it renders it now — falling back
            # to the router would end the turn with no document at all (SPEC-007 §3 п.6).
            logger.warning(
                "formatter.budget_exhausted",
                task_id=selectors.require_task_id(state),
                axis=exc.axis,
                limit=exc.limit,
                actual=exc.actual,
            )
            terminal = await _budget_exhausted_formatter_result(
                cast("AgentGraphState", {**state, "budget_exhausted": exc.axis}),
            )
            if terminal is None:
                raise
            return terminal
        result = formatter_output_to_task_result(
            agent_output,
            task_id=task_input.task_id,
            agent_role=agent.config.role,
        )
        result = await _gate_meta_answer(result, state)
        return cast("AgentGraphState", {"formatted": result, "answer_path": "formatter_llm"}), result

    return await run_logged_node(agent=agent, node_name=GRAPH_NODE_FORMATTER, state=state, run=run)


async def _gate_meta_answer(
    result: FormatterTaskResult,
    state: AgentGraphState,
) -> FormatterTaskResult:
    """Fail closed when a phatic answer became a report about the turn's plumbing (I20).

    Tripwire, not a second writer (ADR 0020 / 0028): never swap the body for a canned
    greeting. ``repair=drop_title`` is schema chrome on a spoken line — strip the title
    and keep ``success`` (live defect: title_on_utterance on every social made the turn
    look reviewed/broken). ``repair=replace`` means the body itself is a report — keep
    the words under ``requires_review``.
    """
    document = result.output
    if document is None:
        return result
    task_kind = selectors.resolved_task_kind(state)
    inapplicable = _meta_gate_inapplicable(state)
    if inapplicable is not None:
        # A phatic *label* is not proof the turn is phatic. A follow-up mislabelled
        # ``social_conversation`` still carries a real answer; replacing it with the
        # greeting is the "streamed an answer, then swapped in one line" defect (live
        # 2026-11-25). The gate still protects every new-topic greeting (I20).
        logger.info(
            "formatter.meta_answer_skipped",
            task_id=selectors.require_task_id(state),
            task_kind=task_kind,
            reason=inapplicable,
        )
        return result
    verdict = MetaAnswerPolicy.evaluate(task_kind=task_kind, document=document)
    if not verdict.leaked:
        return result
    kept = document.model_copy(update={"title": None})
    if verdict.repair == "drop_title":
        # Title-only chrome: after the strip the body is already an utterance.
        logger.info(
            "formatter.meta_answer_title_dropped",
            task_id=selectors.require_task_id(state),
            task_kind=task_kind,
            reason=verdict.reason,
            body_chars=len(kept.plain_text()),
        )
        agent_metrics.record_node_execution("formatter", f"meta_answer_title_dropped:{verdict.reason}")
        return result.model_copy(update={"output": kept})
    logger.warning(
        "formatter.meta_answer_kept",
        task_id=selectors.require_task_id(state),
        task_kind=task_kind,
        reason=verdict.reason,
        repair=verdict.repair,
        painted=_preview_already_painted_body(document),
        body_chars=len(kept.plain_text()),
        title_len=len((document.title or "").strip()),
    )
    agent_metrics.record_node_execution("formatter", f"meta_answer_kept:{verdict.reason}")
    kept = kept.model_copy(update={"meta": kept.meta.model_copy(update={"requires_review": True})})
    return result.model_copy(update={"output": kept, "requires_review": True})


def _preview_already_painted_body(document: ContentDocument) -> bool:
    """True when the SSE preview already showed this document's body to the user."""
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    bridge = get_turn_sse_bridge()
    if bridge is None or not bridge.has_emitted_answer:
        return False
    return bridge.answer_already_painted(document.plain_text())


def _meta_gate_inapplicable(state: AgentGraphState) -> str | None:
    """Why the phatic shape gate must not judge this turn, or ``None`` when it must.

    The guard's evidence is document shape, and shape cannot tell a report about our
    payload from a substantive answer whose intent the classifier clipped to
    ``social_conversation``. Structural facts that say the turn carries an answer:

    * ``continuation_kind`` is not ``new_topic`` — the ask continues the dialog, so a
      rich reply is the answer to it (ContinuityPolicy already resolved the reference);
    * the turn has worker material — the writer was given content, not a phatic stimulus;
    * the user's words are not phatic-only *and* a prior assistant body exists — a
      revision like «я просил тезисный анализ» after a document answer is a task ask
      mislabelled social (live 2026-12-01), not a greeting the tripwire owns.

    The live leak the gate exists for is a new-topic greeting with no material, and
    that path stays gated (I20).
    """
    intent = selectors.routing_intent(state)
    if intent is not None and intent.continuation_kind != "new_topic":
        return "continuation"
    if (selectors.resolved_worker_summary(state) or "").strip():
        return "worker_material"
    from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

    user_text = selectors.resolved_user_text(state)
    prior = (selectors.resolved_prior_assistant_content(state) or "").strip()
    if prior and user_text and not ExtractAdmissionPolicy.is_phatic_only(user_text):
        return "substantive_follow_up"
    return None


async def _budget_exhausted_formatter_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Terminal answer for a turn whose model requests were refused (SPEC-007 §3).

    The Formatter is the *existing* terminal writer — no third writer is introduced for the
    failure path (I11). It renders per intent: ``honest_exit`` from ``findings``/``missing[]``,
    the greeting, the stored identity fact, a capability card or a clarification card. The
    profile is read only for the two cards that need it (greeting name, identity fact); a
    turn that never learned its intent reads nothing and answers honestly. If the copy for
    the locale is missing, the flag stays and the caller reports an honest defect instead of
    painting an empty card.
    """
    from palatium_ai.application.orchestration import writer

    axis = state.get("budget_exhausted")
    if not axis:
        return None
    profile = await _formatter_profile(state) if _terminal_profile_needed(state) else None
    result = writer.render_budget_exhausted(state, profile=profile)
    if result is None:
        return None
    return (
        cast(
            "AgentGraphState",
            {"formatted": result, "budget_exhausted": axis, "answer_path": "budget_exhausted"},
        ),
        result,
    )


def _terminal_profile_needed(state: AgentGraphState) -> bool:
    """Only the identity card reads the profile on exhaustion (SPEC-007 §3).

    Social is composed (ADR 0020) and exits honestly when exhausted — no greeting
    template needs a name. An unclassified turn has no intent to read the profile
    *for* — and calling ``resolved_task_kind`` here would make ``ContinuityPolicy``
    invent ``clarification_needed`` before the writer ever asked whether the turn
    knows what was asked.
    """
    if selectors.classified_task_kind(state) is None and selectors.routing_intent(state) is None:
        return False
    return selectors.resolved_task_kind(state) == "identity_question"


async def _terminal_formatter_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Answers this node owes without touching a model, in priority order (SPEC-007 §3).

    One ordered list instead of four ``if`` ladders: the exhaustion answer outranks a
    deterministic render (it is the same render, chosen by ``budget_exhausted_writer``), and
    both outrank an MCP failure notice. Order is the contract, so it lives in one place.

    The capture confirmation opens it (owner hypothesis X1): when this turn *is* the answer to
    the assistant's own slot question, the turn owes the stored fact, not a greeting. The
    value was written pre-graph, so the confirmation is a read, and no model is involved.

    A live social turn is deliberately NOT in this list: the greeting is language, and the
    writer composes it with `KNOWN FACTS`/`ADDRESS FORMALITY` (ADR 0020). The template comes
    back only through ``budget_exhausted`` above — the row still owes a greeting when no call
    is left.
    """
    confirmed = await _profile_slot_answer_result(state)
    if confirmed is not None:
        return confirmed
    hypothesis = await _profile_name_hypothesis_result(state)
    if hypothesis is not None:
        return hypothesis
    if state.get("budget_exhausted"):
        # The exhaustion renderer is the only answer allowed here: a locale without copy is
        # a defect, not a reason to fall back to another deterministic path (I7).
        return await _budget_exhausted_formatter_result(state)
    for produce_deterministic in (
        _attachment_failure_formatter_result,
        _formatter_deterministic_result,
        _mcp_failure_formatter_result,
    ):
        result = produce_deterministic(state)
        if result is not None:
            return result
    return None


async def _profile_slot_answer_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Confirm the slot value this turn carried — from the fact, not with a question.

    The turn that answered a name ask used to fall into the social branch and greet the
    user again, because nothing tied the short reply to the question. The value is stored
    by the runner before the graph runs (``profile_slot_answer``), so the confirmation is
    the same fact renderer as «как меня зовут?»: one wording, zero model calls.

    Address-preference applies («обращайся по имени» / possessive) use
    ``address_preference_ack`` («Хорошо, {firstName}») — not «Вас зовут …» (P3b).
    """
    captured = selectors.resolved_profile_slot_answer(state)
    if not captured:
        return None
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.services.identity_reply import (
        is_address_preference_reason,
        render_address_preference_ack,
    )
    from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock

    locale = selectors.resolved_response_locale(state) or "ru-RU"
    reason = str(captured.get("reason") or "")
    value = str(captured.get("value") or "").strip()
    if is_address_preference_reason(reason) and value:
        text = render_address_preference_ack(value, locale=locale)
        if text.strip():
            document = ContentDocument(
                schema_version=1,
                locale=locale,
                title="",
                blocks=(ParagraphBlock(type="paragraph", text=text),),
                actions=(),
                meta=DocumentMeta(
                    confidence=1.0,
                    requires_review=False,
                    interaction="none",
                    source_refs=(),
                ),
            )
            emit_content_document(document)
            result = FormatterTaskResult(
                task_id=selectors.require_task_id(state),
                agent_role="identity_reply",
                status="success",
                confidence=1.0,
                requires_review=False,
                output=document,
            )
            logger.info(
                "agent.profile_slot_answer",
                task_id=result.task_id,
                thread_id=selectors.resolved_thread_id(state),
                slot=captured.get("slot", ""),
                reason=reason,
            )
            return (
                cast("AgentGraphState", {"formatted": result, "answer_path": "profile_slot_answer"}),
                result,
            )

    profile = await _formatter_profile(state)
    document = _identity_content_document(state=state, profile=profile)
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="identity_reply",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=document,
    )
    logger.info(
        "agent.profile_slot_answer",
        task_id=result.task_id,
        thread_id=selectors.resolved_thread_id(state),
        slot=captured.get("slot", ""),
        reason=reason,
    )
    return cast("AgentGraphState", {"formatted": result, "answer_path": "profile_slot_answer"}), result


async def _profile_name_hypothesis_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Bare name without a slot ask: ask «Тебя зовут X?»; verified write waits for confirm."""
    pending = selectors.resolved_profile_name_hypothesis(state)
    if not pending:
        return None
    from datetime import UTC, datetime

    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.services.identity_reply import render_identity_reply
    from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
    from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection, profile_entry_key

    value = pending["value"]
    owner = str(state.get("user_id") or "unknown")
    locale = selectors.resolved_response_locale(state) or "ru-RU"
    # Synthetic inferred projection — same path as an extract hypothesis (ADR 0008).
    profile = ProfileProjection(
        user_id=owner,
        facts=(
            ProfileFact(
                entry_key=profile_entry_key("user.preferred_name"),
                slot="user.preferred_name",
                kind="preference",
                text=f"user.preferred_name: {value}",
                value=value,
                user_id=owner,
                origin="system",
                trust="inferred",
                contains_pii=False,
                valid_at=datetime.now(UTC),
            ),
        ),
    )
    text = render_identity_reply(profile, locale=locale, identity_ask_axis="user.preferred_name")
    if not text.strip():
        return None
    document = ContentDocument(
        schema_version=1,
        locale=locale,
        title="",
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(confidence=0.55, requires_review=False, interaction="none", source_refs=()),
    )
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="identity_reply",
        status="success",
        confidence=0.55,
        requires_review=False,
        output=document,
    )
    logger.info(
        "agent.profile_name_hypothesis",
        task_id=result.task_id,
        thread_id=selectors.resolved_thread_id(state),
    )
    return cast("AgentGraphState", {"formatted": result, "answer_path": "profile_name_hypothesis"}), result


def _attachment_failure_formatter_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Honest answer when every attached file is attached-but-unreadable.

    Trigger is typed state (``AttachmentContextBlock.text_state``), not a text
    heuristic; a worker that successfully read the file via ``read_attachment``
    already has a non-empty draft and keeps it (no false override).
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
    from palatium_ai.application.agents.formatter.messages import localized_message

    ctx = selectors.attachment_context(state)
    if ctx is None or not ctx.all_text_missing:
        return None
    # The user set the files aside («вопрос не про файлы»): the honest-failure line would
    # answer a question they did not ask (055, Level 3 gate). Only an explicit axis can
    # say that — a state without a classification never disowned its uploads, and the
    # fail-closed focus default (P7-A2) must not silence a true "cannot read this file".
    if state.get("classification") is not None and not selectors.uploads_in_scope(state):
        return None
    execution = state.get("execution")
    if execution is not None and execution.status == "success":
        # ``status=success`` is not proof the worker read the file: a summary written
        # *over our own NOTICE body* is what made the unreadable-attachment turn sound
        # like a finding (H9). Only measured findings may keep the draft.
        measured = selectors.resolved_worker_result(state)
        if measured is not None and measured.findings:
            return None
    snapshot = OrchestrationSnapshot.from_state(state)
    task_input = node_inputs.build_formatter_input(snapshot, state)
    text = localized_message(
        task_input.response_locale,
        "attachment_text_unavailable",
        user_text=selectors.resolved_user_text(state),
    )
    if not text:
        return None
    document, _mode = aligned_document_from_source(text, task_input=task_input, confidence=0.0)
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=task_input.task_id,
        agent_role="formatter",
        status="success",
        confidence=document.meta.confidence,
        requires_review=False,
        output=document,
        error="attachment_text_unavailable",
    )
    return cast("AgentGraphState", {"formatted": result}), result


def _mcp_failure_formatter_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Presentation for MCP empty/error. The graph still reaches Formatter.

    Adaptive Grounding ON: ``mcp_empty_result`` is not stubbed here (optional→LLM
    already answered; required→clarification). Tool errors still use localized copy.
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.agents.researcher import (
        MCP_EMPTY_CORPUS_RESULT,
        MCP_EMPTY_RESULT,
        MCP_SERVER_UNAVAILABLE,
        MCP_TOOL_ERROR,
    )
    from palatium_ai.domain.mcp.tool_errors import sed_answer_key

    execution = state.get("execution")
    reason = execution.error if execution is not None else None
    if not isinstance(reason, str):
        return None
    if reason in CONNECTOR_BLOCK_REASONS:
        # S4.4: «сервис не подключён» — это состояние возможности, а не сбой инструмента.
        # Ответ обязан назвать действие (вход/переподключение), иначе пользователь
        # увидит отказ без следующего шага, а модель получила бы повод выдумать результат.
        return _connector_blocked_formatter_result(state, reason=reason)
    empty_reasons = {MCP_EMPTY_RESULT, MCP_EMPTY_CORPUS_RESULT}
    sed_key = sed_answer_key(reason)
    if reason == MCP_SERVER_UNAVAILABLE:
        # Degradation is a capability statement, not an error plaque: name the module
        # and what still works (local uploads) — Level 5, 035.
        return _mcp_degraded_formatter_result(state, reason=reason)
    adaptive = is_adaptive_grounding_enabled((state.get("user_id") or "").strip() or None)
    if reason in empty_reasons and adaptive:
        return None
    if reason not in empty_reasons | {MCP_TOOL_ERROR} and sed_key is None:
        return None
    if reason in empty_reasons and not adaptive:
        from palatium_ai.core.logging import get_logger

        get_logger(__name__).warning(
            "formatter.mcp_empty_stub",
            fallback_disabled=True,
            adaptive_grounding_enabled=False,
            reason=reason,
        )
    snapshot = OrchestrationSnapshot.from_state(state)
    task_input = node_inputs.build_formatter_input(snapshot, state)
    # Flag-off mode has no corpus-specific sentence: the shipped "nothing found" line is
    # the honest stub there, and a catalog key nobody added would silently drop the answer.
    copy_reason = sed_key or (MCP_EMPTY_RESULT if reason == MCP_EMPTY_CORPUS_RESULT else reason)
    text = localized_message(
        task_input.response_locale,
        copy_reason,
        user_text=selectors.resolved_user_text(state),
    )
    if not text:
        return None
    document, _mode = aligned_document_from_source(text, task_input=task_input, confidence=0.0)
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=task_input.task_id,
        agent_role="formatter",
        status="success",
        confidence=document.meta.confidence,
        requires_review=False,
        output=document,
        # The code rides on the result so the persisted turn can mark it replayable
        # (owner step 1.8); empty-search answers stay error-free.
        error=reason if sed_key is not None else None,
    )
    return cast("AgentGraphState", {"formatted": result}), result


def _connector_blocked_formatter_result(
    state: AgentGraphState,
    *,
    reason: str,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Копия «инструмент сервиса недоступен»: что случилось и какое действие остаётся.

    Тот же детерминированный путь, что у деградации MCP (Level 5): модель не пишет этот
    ответ, поэтому выдумать письмо/событие/файл она не может. Варианта «с файлами» здесь
    нет — отказ не про приложенный документ, и лишняя строка ничего бы не сообщила.
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
    from palatium_ai.application.agents.formatter.messages import localized_message

    snapshot = OrchestrationSnapshot.from_state(state)
    task_input = node_inputs.build_formatter_input(snapshot, state)
    text = localized_message(
        task_input.response_locale,
        reason,
        user_text=selectors.resolved_user_text(state),
        formality=selectors.resolved_address_formality(state),
    )
    if not text:
        return None
    document, _mode = aligned_document_from_source(text, task_input=task_input, confidence=0.0)
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=task_input.task_id,
        agent_role="formatter",
        status="success",
        confidence=document.meta.confidence,
        requires_review=False,
        output=document,
        error=reason,
    )
    return cast("AgentGraphState", {"formatted": result}), result


def _mcp_degraded_formatter_result(
    state: AgentGraphState,
    *,
    reason: str,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Degradation copy: name the missing module, offer what still works (Level 5).

    The message variant follows the turn: with local uploads the answer states that
    they can still be analysed; without them it points at the unavailable capability
    instead of pretending the request ran (035).
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
    from palatium_ai.application.agents.formatter.messages import localized_message

    snapshot = OrchestrationSnapshot.from_state(state)
    task_input = node_inputs.build_formatter_input(snapshot, state)
    has_local_files = selectors.uploads_in_scope(state) and bool(selectors.attachment_blocks(state))
    key = f"{reason}_with_files" if has_local_files else reason
    text = localized_message(task_input.response_locale, key, user_text=selectors.resolved_user_text(state))
    if not text:
        return None
    document, _mode = aligned_document_from_source(text, task_input=task_input, confidence=0.0)
    emit_content_document(document)
    result = FormatterTaskResult(
        task_id=task_input.task_id,
        agent_role="formatter",
        status="success",
        confidence=document.meta.confidence,
        requires_review=False,
        output=document,
        error=reason,
    )
    return cast("AgentGraphState", {"formatted": result}), result


def _formatter_deterministic_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Answers that must not depend on a model: refusal first, then clarification.

    Refusal outranks clarification on purpose. A refusal carries a machine reason that says the
    worker already produced prose we could not support; asking the user for another file while
    that text is still in state would let the Formatter paint it.
    """
    refusal = _formatter_refusal_result(state)
    if refusal is not None:
        return refusal
    if state.get("requires_clarification"):
        return _formatter_clarification_result(state)
    return None


def _formatter_refusal_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """Deterministic honest refusal for a ``refusal_reason`` set by a worker (SPEC-001 §4).

    Not a model call on purpose. The answer this replaces was unsupported prose; asking a
    Formatter LLM to "explain that you cannot answer" gives the same model another chance to
    restate the unsupported claim. Page coverage is still painted when the reader measured
    pages; internal bookkeeping (searched-fields / evidence ratios / chunk tokens) is never
    painted — the refusal sentence itself names the search and the next step (P7-1E).
    """
    reason = str(state.get("refusal_reason") or "").strip()
    if not reason:
        return None
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.coverage_lines import coverage_read_line
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock

    snapshot = OrchestrationSnapshot.from_state(state)
    task_input = node_inputs.build_formatter_input(snapshot, state)
    user_text = selectors.resolved_user_text(state)
    locale = task_input.response_locale
    measured = _measured_worker_result(state)
    measured_missing = measured.missing if measured is not None else ()
    field_bits = [item.removeprefix("fields=") for item in measured_missing if item.startswith("fields=")]
    # H8: «после поиска не найдено» is not the same statement as «в документе не указано».
    # The scope the measurement recorded picks the copy; without a full read only the
    # inspected part may be described, and with no located field the generic line stays.
    scope_key = (
        {
            "document": "grounding_required_field_absent_document",
            "partial_read": "grounding_required_field_absent_partial",
        }.get(measured.missing_scope)
        if measured is not None and field_bits
        else None
    )
    text = localized_message(locale, reason, user_text=user_text)
    if scope_key:
        scoped = localized_message(locale, scope_key, user_text=user_text)
        with contextlib.suppress(KeyError, IndexError, ValueError):
            if scoped:
                text = scoped.format(fields=field_bits[0])
    if not text:
        return None
    blocks = [ParagraphBlock(type="paragraph", text=text)]
    # P7-1E: no searched-fields / chunk bookkeeping line. It printed «Искал поля: —.
    # Просмотрено фрагментов: all_read.» — service tokens inside a person's answer — and
    # when no field was searched the template carried an em-dash instead of saying nothing.
    # The refusal sentence above already states the search and the next step.
    if measured is not None:
        # P2a: no coverage_read for fragment units / unknown totals on refusal —
        # only real page coverage when the reader measured pages. A measured read exists
        # exactly because a source answered this turn (P7-A4 keeps sourceless turns from
        # measuring at all), so the refusal line stays tied to the measurement.
        read_line = ""
        coverage = measured.coverage
        if coverage.unit_kind == "page" and coverage.units_total is not None:
            read_line = coverage_read_line(
                coverage,
                locale=task_input.response_locale,
                user_text=user_text,
                read_complete=measured.read_complete,
            )
        if read_line:
            blocks.append(ParagraphBlock(type="paragraph", text=read_line))
    doc = ContentDocument(
        schema_version=1,
        locale=selectors.resolved_response_locale(state),
        title=None,
        blocks=tuple(blocks),
        actions=(),
        meta=DocumentMeta(
            confidence=1.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )
    emit_content_document(doc)
    result = FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="formatter",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=doc,
        error=reason,
    )
    return cast("AgentGraphState", {"formatted": result}), result


def _measured_worker_result(state: AgentGraphState) -> WorkerResult | None:
    """The measured record on this turn, when the worker produced one."""
    return selectors.resolved_worker_result(state)


def _formatter_clarification_result(
    state: AgentGraphState,
) -> tuple[AgentGraphState, FormatterTaskResult] | None:
    """The question the turn asked, or nothing — never a bare «?» (owner hypothesis X5).

    ``clarification_question`` is data the classifier/continuity set, and
    ``clarification_reason`` is a machine code the worker set when it named the gap without
    writing the question (S1). ``clarification_line`` resolves the precedence and the locale;
    when neither yields a sentence the turn has nothing to ask, and the caller fails closed
    (no document) instead of painting punctuation.
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
    from palatium_ai.application.agents.formatter.messages import clarification_line
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock

    locale = selectors.resolved_response_locale(state)
    question = clarification_line(
        locale,
        question=str(state.get("clarification_question") or ""),
        reason=str(state.get("clarification_reason") or ""),
        user_text=selectors.resolved_user_text(state),
    )
    if not question:
        logger.error(
            "answer.clarification_question_missing",
            task_id=str(state.get("task_id") or ""),
            thread_id=selectors.resolved_thread_id(state),
        )
        return None
    doc = ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=question[:8000]),),
        actions=(),
        meta=DocumentMeta(
            confidence=1.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )
    emit_content_document(doc)
    result = FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="formatter",
        status="success",
        confidence=1.0,
        requires_review=False,
        output=doc,
    )
    return cast("AgentGraphState", {"formatted": result, "answer_path": "clarification"}), result


def route_after_context(
    state: AgentGraphState,
) -> Literal["researcher", "coder", "analyst", "parallel_workers", "critic", "formatter"]:
    if state.get("budget_exhausted"):
        # SPEC-007: skipping the rest of the pipeline is the point — every step below would
        # spend a request the turn no longer has, and the Formatter owes the answer.
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_FORMATTER,
            reason="budget_exhausted",
        )
    if state.get("requires_clarification"):
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_FORMATTER,
            reason="requires_clarification",
        )
    snapshot = OrchestrationSnapshot.from_state(state)
    strategy = snapshot.selected_strategy
    # Clarify and true response_formatting skip Critic at the edge (CriticPolicy would
    # passthrough). Social also uses format_only (2026) — must go through Critic.
    if strategy == "clarify":
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_FORMATTER,
            reason="strategy_clarify",
        )
    if strategy == "format_only" and snapshot.task_kind == "response_formatting":
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_FORMATTER,
            reason="format_only",
        )
    steps = selectors.execution_plan_steps(state)
    if ParallelWorkerPolicy.decide_from_steps(steps).parallel:
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_PARALLEL_WORKERS,
            reason="parallel_workers",
        )
    if strategy in CODER_STRATEGIES:
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_CODER,
            reason=str(strategy),
        )
    if strategy in ANALYST_STRATEGIES:
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_ANALYST,
            reason=str(strategy),
        )
    if strategy in RESEARCHER_STRATEGIES or strategy in WORKER_STRATEGIES:
        return _record_handoff(
            from_node=GRAPH_NODE_WEAVING,
            to_node=GRAPH_NODE_RESEARCHER,
            reason=str(strategy),
        )
    return _record_handoff(
        from_node=GRAPH_NODE_WEAVING,
        to_node=GRAPH_NODE_CRITIC,
        reason=str(strategy),
    )


def route_after_worker(state: AgentGraphState) -> Literal["critic", "formatter"]:
    """I2 at the graph level: a refusal never passes through Critic or Formatter prose.

    The worker node already wrote the typed reason, because a router must stay pure in
    LangGraph. Only ``refusal_reason`` takes the short edge: a refusal is rendered from a
    machine code, and letting a model rewrite it would give the unsupported answer a second
    chance to be restated. Clarification keeps its existing path (Critic → Formatter), where
    ``route_after_critic`` already ends the turn — changing that is a separate decision.
    """
    if state.get("budget_exhausted"):
        # SPEC-007: no revision loop on a turn out of calls — Critic would be refused too, and
        # the partial answer must reach the user (or the honest exit) without more prose.
        return _record_handoff(
            from_node=GRAPH_NODE_RESEARCHER,
            to_node=GRAPH_NODE_FORMATTER,
            reason="budget_exhausted",
        )
    if (state.get("refusal_reason") or "").strip():
        return _record_handoff(
            from_node=GRAPH_NODE_RESEARCHER,
            to_node=GRAPH_NODE_FORMATTER,
            reason="grounding_required_no_evidence",
        )
    return _record_handoff(
        from_node=GRAPH_NODE_RESEARCHER,
        to_node=GRAPH_NODE_CRITIC,
        reason="worker_ready",
    )


def route_after_agentless_stage(
    *,
    from_node: GraphNodeId,
    to_node: GraphNodeId,
    reason: str = "stage_ready",
) -> Callable[[AgentGraphState], GraphNodeId]:
    """Wrap an unconditional stage edge so an exhausted turn goes to the Formatter instead.

    ``continuation → supervisor → weaving`` and ``coder/analyst/parallel → critic`` are
    static edges: they exist because those stages always run. A turn that already has no
    budget left must not walk them — each would be refused and the turn would end without a
    writer. The normal next node is passed in, so a new static edge cannot forget the case.
    """

    def route(state: AgentGraphState) -> GraphNodeId:
        if state.get("budget_exhausted"):
            return _record_handoff(from_node=from_node, to_node=GRAPH_NODE_FORMATTER, reason="budget_exhausted")
        return _record_handoff(from_node=from_node, to_node=to_node, reason=reason)

    return route


def _fold_task_state_into_ask(task_state: object, *, raw_ask: str, effective: str) -> str:
    """P3: continue / short clarify → fold open user_goal + pending checklist into the ask.

    Seam 3b (owner step 4): a self-profile ask («мой отдел») is never folded into the
    previous goal — the goal's words («документы по сделке») would re-route the ask to
    document search and turn a question about the asker into a document question.
    """
    from palatium_ai.domain.mcp.edms_lexicon import text_asks_edms_self_profile
    from palatium_ai.domain.turn.task_state import TaskState, TaskStatePolicy

    if text_asks_edms_self_profile(raw_ask):
        return effective
    if not isinstance(task_state, TaskState):
        return effective
    goal_rewrite = TaskStatePolicy.continue_effective_text(task_state, raw_ask=raw_ask)
    return goal_rewrite or effective


def _worker_sources_used(result: object) -> tuple[str, ...]:
    output = getattr(result, "output", None)
    sources = getattr(output, "sources_used", None) if output is not None else None
    if not sources:
        return ()
    return tuple(str(item) for item in sources if str(item).strip())


def _task_state_after_worker(
    state: AgentGraphState,
    worker_result: object | None,
    *,
    sources_used: tuple[str, ...],
) -> object | None:
    """P4: write covered chunk ids + subgoal done/missing from measured findings."""
    from palatium_ai.domain.agents.evidence import WorkerResult
    from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy
    from palatium_ai.domain.turn.task_state import TaskState

    current = state.get("task_state")
    if not isinstance(current, TaskState) or not current.is_open:
        return None
    if not isinstance(worker_result, WorkerResult):
        return None
    updated = current
    chunk_ids = tuple(sid for sid in sources_used if sid.startswith(("chunk:", "chunk_search:")))
    # Normalise chunk_search:chunk:N → chunk:N
    normalised = tuple(sid.removeprefix("chunk_search:") if sid.startswith("chunk_search:") else sid for sid in chunk_ids)
    if normalised:
        updated = updated.with_covered(*normalised)
    confirmed = {rid for finding in worker_result.findings for rid in finding.requirement_ids if rid and rid != "absent"}
    pending = ValueGroundingPolicy.pending_fields(
        expected=tuple(item.id for item in updated.subgoals),
        findings=worker_result.findings,
    )
    for subgoal in updated.subgoals:
        if subgoal.id in confirmed:
            updated = updated.with_subgoal_status(subgoal.id, "done")
        elif subgoal.id in pending and subgoal.status == "pending":
            updated = updated.with_subgoal_status(subgoal.id, "missing")
    return updated if updated is not current else None


def _goal_topic_miss(state: AgentGraphState) -> bool:
    """True when an open user_goal is not held by the current worker draft (P3)."""
    from palatium_ai.domain.turn.task_state import TaskStatePolicy

    task_state = state.get("task_state")
    if task_state is None or not task_state.is_open:
        return False
    draft = selectors.resolved_worker_summary(state) or ""
    return not TaskStatePolicy.answer_holds_goal(draft, task_state)


def _topic_verifier_applies(state: AgentGraphState) -> bool:
    """The goal-topic verifier judges a *grounded worker draft*; nothing else has one (P3).

    Two conditions, both from turn state (no task-kind branches):

    * the strategy must be a worker strategy that writes the answer;
    * the turn's effective grounding must not be ``none`` — a social/identity ask
      (``grounding: none``) is composed prose, so ``answer_holds_goal`` on its draft is
      meaningless and the honest exit would replace a legitimate answer with a clarify
      (golden ``test_addressing_behaviour``, ADR 0020).

    Seam 3b (owner step 4): a self-identity ask («мои роли», «мой отдел», «кто я в СЭД»)
    is answered from the employee card, not from the open document goal. Its draft is the
    source of the answer (``get_current_user``), so judging it by the goal's terms marked
    a correct roles answer «не по вопросу» and the revision hint then rewrote it into the
    prior document analysis (live P8 d13_roles/thread_files, 5/5). Route precedence is
    read from the same closed lexicon the Continuity route uses — no phrase matching here.
    """
    from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_self_identity

    if text_signals_edms_self_identity(str(state.get("user_text") or "")):
        return False
    snapshot = OrchestrationSnapshot.from_state(state)
    if selectors.resolved_grounding(state) == "none":
        return False
    if snapshot.selected_strategy in WORKER_STRATEGIES:
        return True
    return ParallelWorkerPolicy.decide_from_steps(selectors.execution_plan_steps(state)).parallel


def _route_goal_topic_revision(state: AgentGraphState) -> Literal["quality_revision"] | None:
    """One topic-verifier revision when the draft drifts off the open user_goal."""
    if not _goal_topic_miss(state) or int(state.get("goal_topic_retries") or 0) >= 1:
        return None
    if _topic_verifier_applies(state):
        return "quality_revision"
    return None


def _route_critic_quality_revision(state: AgentGraphState) -> Literal["quality_revision"] | None:
    critic = state.get("critic")
    if critic is None or not critic.requires_review:
        return None
    count = int(state.get("revisions_count") or 0)
    if count >= max_quality_revisions():
        return None
    snapshot = OrchestrationSnapshot.from_state(state)
    if snapshot.selected_strategy in WORKER_STRATEGIES:
        return "quality_revision"
    if ParallelWorkerPolicy.decide_from_steps(selectors.execution_plan_steps(state)).parallel:
        return "quality_revision"
    return None


def route_after_critic(state: AgentGraphState) -> Literal["quality_revision", "formatter"]:
    """Critic → worker revision loop (bounded) or Formatter (HITL/finalize)."""
    if state.get("budget_exhausted"):
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_FORMATTER,
            reason="budget_exhausted",
        )
    # Required-empty clarification and terminal MCP empty/error cannot improve via revision.
    if state.get("requires_clarification"):
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_FORMATTER,
            reason="requires_clarification",
        )
    # I2 safety net for worker paths that reach Critic (parallel, coder, analyst): a refusal
    # written by a worker is rendered, never revised into prose.
    if (state.get("refusal_reason") or "").strip():
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_FORMATTER,
            reason="grounding_required_no_evidence",
        )
    if _terminal_mcp_worker_failure(state):
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_FORMATTER,
            reason="terminal_mcp_failure",
        )
    if _route_goal_topic_revision(state) is not None:
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_QUALITY_REVISION,
            reason="goal_topic_miss",
        )
    if _route_critic_quality_revision(state) is not None:
        reason = (
            "requires_review_parallel"
            if ParallelWorkerPolicy.decide_from_steps(selectors.execution_plan_steps(state)).parallel
            and OrchestrationSnapshot.from_state(state).selected_strategy not in WORKER_STRATEGIES
            else "requires_review"
        )
        return _record_handoff(
            from_node=GRAPH_NODE_CRITIC,
            to_node=GRAPH_NODE_QUALITY_REVISION,
            reason=reason,
        )
    return _record_handoff(
        from_node=GRAPH_NODE_CRITIC,
        to_node=GRAPH_NODE_FORMATTER,
        reason="finalize",
    )


def _terminal_mcp_worker_failure(state: AgentGraphState) -> bool:
    """True when Researcher already closed on empty/error MCP — no revision can help.

    A rendered clarification is **not** a failure: the worker asked the user a question
    instead of producing prose, and the turn ends in Formatter with ``requires_clarification``.
    Such a turn must never be labelled ``terminal_mcp_failure`` (repro: empty-corpus
    clarification showed up under the failure handoff reason instead of its own).
    """
    from palatium_ai.domain.agents.researcher import (
        ATTACHMENT_REFERENCE_UNRESOLVED,
        MCP_EMPTY_CORPUS_RESULT,
        MCP_EMPTY_RESULT,
        MCP_SERVER_UNAVAILABLE,
        MCP_TOOL_ERROR,
    )

    if state.get("requires_clarification"):
        return False
    execution = state.get("execution")
    if execution is None or execution.status == "success":
        return False
    if getattr(execution, "cannot_answer_without_source", False):
        return True
    reason = execution.error
    return isinstance(reason, str) and reason in {
        MCP_EMPTY_RESULT,
        # An empty scope will not fill itself on a retry either — same terminal gate.
        MCP_EMPTY_CORPUS_RESULT,
        MCP_TOOL_ERROR,
        # A downed module will not come back within one revision: report degradation.
        MCP_SERVER_UNAVAILABLE,
        # The thread's file set cannot change on retry: revision is pure waste.
        ATTACHMENT_REFERENCE_UNRESOLVED,
        # S4.4: connection state is a fact outside the turn — a revision would replay the
        # same refusal and, worse, could replay a plan built while the account was connected.
        *CONNECTOR_BLOCK_REASONS,
    }


def route_after_quality_revision(
    state: AgentGraphState,
) -> Literal["researcher", "coder", "analyst", "parallel_workers", "formatter"]:
    if state.get("budget_exhausted"):
        return _record_handoff(
            from_node=GRAPH_NODE_QUALITY_REVISION,
            to_node=GRAPH_NODE_FORMATTER,
            reason="budget_exhausted",
        )
    if ParallelWorkerPolicy.decide_from_steps(selectors.execution_plan_steps(state)).parallel:
        return _record_handoff(
            from_node=GRAPH_NODE_QUALITY_REVISION,
            to_node=GRAPH_NODE_PARALLEL_WORKERS,
            reason="parallel_workers",
        )
    snapshot = OrchestrationSnapshot.from_state(state)
    strategy = snapshot.selected_strategy
    if strategy in CODER_STRATEGIES:
        return _record_handoff(
            from_node=GRAPH_NODE_QUALITY_REVISION,
            to_node=GRAPH_NODE_CODER,
            reason=str(strategy),
        )
    if strategy in ANALYST_STRATEGIES:
        return _record_handoff(
            from_node=GRAPH_NODE_QUALITY_REVISION,
            to_node=GRAPH_NODE_ANALYST,
            reason=str(strategy),
        )
    return _record_handoff(
        from_node=GRAPH_NODE_QUALITY_REVISION,
        to_node=GRAPH_NODE_RESEARCHER,
        reason=str(strategy),
    )


class TaskResultStub:
    """Placeholder when ClarifyError short-circuits context weaver."""

    status = "partial"
    confidence = 0.5
    requires_review = True
