# src/palatium_ai/application/services/intent_hitl_flow.py

"""HITL choice / quality / tool-approval flows for IntentService."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID

from langgraph.types import Command

from palatium_ai.application.orchestration.policy import shipped_policy_version
from palatium_ai.application.orchestration.run_config import build_graph_run_config
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.hitl_service import HitlInvalidActionError
from palatium_ai.application.services.intent_turn_helpers import (
    FinalizedTurn,
    argument_preview,
    assistant_turn_content,
    assistant_turn_payload,
    enqueue_turn_extract,
    extract_interrupt,
    response_preview,
    snapshot_awaits_resume,
    tenant_budget_key,
    turn_revision,
    write_audit,
)
from palatium_ai.application.services.turn_persistence import is_turn_persistence_suppressed
from palatium_ai.application.services.turn_state_session_repo import project_turn_state
from palatium_ai.core.config.settings import get_settings
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.hop_timings import turn_hop_timings
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.core.observability.turn_tool_ledger import turn_tool_ledger_scope
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import ActionSpec, CalloutBlock, ContentDocument, DocumentMeta, HeadingBlock, ParagraphBlock
from palatium_ai.domain.hitl.cards import HITLCardView, clamp_ttl_seconds
from palatium_ai.domain.hitl.file_choice import (
    HITL_FILE_CHOICE_DISMISS_REASON_KEY,
    HITL_FILE_CHOICE_DISMISSED_N_KEY,
    HITL_FILE_CHOICE_MAP_KEY,
    HITL_FILE_CHOICE_REOFFER_KEY,
    FileChoiceCardPolicy,
)
from palatium_ai.domain.mcp.tool_policy import risk_score_for_tier
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

if TYPE_CHECKING:
    from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
    from palatium_ai.application.services.cost_budget import CostBudgetService
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.application.services.intent_graph_runner import IntentGraphRunner
    from palatium_ai.application.services.interaction_assembler import AssembledInteraction
    from palatium_ai.application.services.kill_switch import KillSwitchService
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.application.services.option_synthesizer import OptionSynthesizer
    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.domain.hitl.copy import HitlTurnRefusalCopy
    from palatium_ai.domain.hitl.interaction_policy import HitlCardPlan
    from palatium_ai.domain.memory.ports import DialogTurnStore
    from palatium_ai.domain.memory.turns import DialogTurnWindow

logger = get_logger(__name__)


def _cards_by_purpose(cards: Sequence[HITLCardView]) -> dict[str, int]:
    """Counts per HITL card purpose for the turn trace; counts only, never card text.

    P9 6.1 owner decision 7: the trace has to say *which* card the turn minted (and why a
    quality-review card was or was not offered) so a missing card is measurable without
    changing what the turn delivers.
    """
    counts: dict[str, int] = {}
    for card in cards:
        counts[card.purpose] = counts.get(card.purpose, 0) + 1
    return counts


def max_quality_revisions() -> int:
    """Effective revise budget: the policy knob, capped by the deployed ceiling (065).

    Two numbers used to disagree without anyone noticing: ``policy.yaml`` shipped
    ``budgets.max_revisions: 1`` and **nothing read it**, while the live bound was
    ``MAX_QUALITY_REVISIONS`` (default 2). An operator who set the policy number to 0 to stop
    the Critic loop still got two revisions, and the row's ``max_llm_calls`` was exceeded by
    two calls per revision (MASTER_PLAN §3.2.7 п.9).

    Now the policy knob governs and the environment value stays a **ceiling**: the deployment's
    ``MAX_QUALITY_REVISIONS`` (ADR 0009) is the hard limit an operator cannot raise from a data
    file, so ``min(policy, ceiling)`` is the single number both the graph route
    (``orchestration/nodes.py``) and the HITL resume path read. Reading ``policy`` through the
    module (not a name imported at load) keeps the accessor patchable in tests, the same rule
    the formatter temperature probe had to obey.
    """
    from palatium_ai.application.orchestration import policy

    ceiling = get_settings().observability.max_quality_revisions
    declared = policy.shipped_policy().budgets.max_revisions
    return max(0, min(declared, ceiling))


#: Removed 2026-11-26: a module constant holding ``2`` while the effective bound is ``1`` was a
#: third number with no reader — the same «declared, shipped, ignored» defect this accessor now
#: closes. Keep the single reading above; a caller that needs the bound calls it.

ProcessTurn = Callable[..., Awaitable[FinalizedTurn]]


def _refusal_result(
    *,
    task_id: str,
    locale: str,
    copy: HitlTurnRefusalCopy,
    error_code: str,
    requires_review: bool = False,
) -> FormatterTaskResult:
    """A turn the user asked for and the server cannot deliver, as a typed answer (F25).

    The branch used to return ``output=None`` plus an English sentence in ``error``. Three
    carriers painted that sentence as if it were the answer: the live bubble (the client
    renders ``result.error``), the hydrated turn (``content`` was the same string) and the
    next turn's dialog window (the model read it as the assistant's last words).

    ``error_code`` stays on the result as a *code* — logs, ``last_error`` and the repeat
    fuse read it — but it is never prose and never the answer: the document below is.
    """
    return FormatterTaskResult(
        task_id=task_id,
        agent_role="formatter",
        status="failure",
        confidence=0.0,
        requires_review=requires_review,
        output=ContentDocument(
            locale=locale or "und",
            title=copy.title,
            blocks=(
                HeadingBlock(level=2, text=copy.heading, icon="shield"),
                ParagraphBlock(text=copy.body),
            ),
            meta=DocumentMeta(confidence=0.0, requires_review=requires_review, source_refs=()),
        ),
        hitl_cards=(),
        error=error_code,
    )


class IntentHitlFlow:
    """Choice resume, quality approve/revise, tool-approval interrupt + resume."""

    def __init__(
        self,
        *,
        graph_runner: IntentGraphRunner,
        session_service: SessionService,
        hitl_service: HitlService,
        kill_switch: KillSwitchService,
        cost_budget: CostBudgetService,
        process_turn: ProcessTurn,
        dialog_turn_store: DialogTurnStore | None = None,
        consolidation: MemoryExtractService | None = None,
        option_synthesizer: OptionSynthesizer | None = None,
        file_reference_resolver: AttachmentReferenceResolver | None = None,
    ) -> None:
        self._graph_runner = graph_runner
        self._session_service = session_service
        self._hitl_service = hitl_service
        self._kill_switch = kill_switch
        self._cost_budget = cost_budget
        self._process_turn = process_turn
        self._dialog_turn_store = dialog_turn_store
        self._consolidation = consolidation
        self._option_synthesizer = option_synthesizer
        self._file_reference_resolver = file_reference_resolver

    async def process_hitl_choice(
        self,
        *,
        thread_id: str,
        action_id: str,
        card: HITLCardView,
        user_id: str | None = None,
        org_id: str | None = None,
        is_admin: bool = False,
        action_ids: tuple[str, ...] | list[str] | None = None,
    ) -> FinalizedTurn:
        """Resume after user_choice: action_id-bound text, never raw option.label as intent."""
        from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy
        from palatium_ai.domain.hitl.file_choice import FileChoiceCardPolicy

        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=False,
        )
        selected_ids = tuple(action_ids or ())
        if selected_ids and action_id not in selected_ids:
            selected_ids = (action_id, *selected_ids)
        if not selected_ids:
            selected_ids = (action_id,)
        # Preserve card order for multi-select (ordinal stability / fence budget).
        order = {option.action_id: index for index, option in enumerate(card.options)}
        selected_ids = tuple(sorted(dict.fromkeys(selected_ids), key=lambda item: order.get(item, 10_000)))
        selection = ChoiceResumePolicy.selection_from_card(card, action_id)
        if len(selected_ids) > 1:
            labels = [next(option.label for option in card.options if option.action_id == selected) for selected in selected_ids]
            selection = selection.model_copy(update={"label": "; ".join(labels)})
        safe_text = ChoiceResumePolicy.graph_user_text(selection)
        chosen_files = await self._chosen_attachments(
            action_ids=selected_ids,
            card=card,
            thread_id=thread_id,
            user_id=user_id,
        )
        capped = FileChoiceCardPolicy.cap_attachment_ids(chosen_files)
        attachment_ids = [item for item in capped if item is not None] or None
        # Pending sticky stays in session for SB2 rehydrate only when Continuity
        # trusts a file-bound format/answer — never treat as explicit upload (055).
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={
                "hitl_resume_kind": selection.resume_kind,
                "hitl_action_id": selection.action_id,
                "hitl_action_ids": ",".join(selected_ids),
                "last_operation": "hitl_choice",
            },
            status="active",
        )
        return await self._process_turn(
            text=safe_text,
            thread_id=thread_id,
            user_id=user_id,
            org_id=org_id,
            is_admin=is_admin,
            attachment_ids=attachment_ids,
            # The envelope is server-minted from the card; sanitizing it would break the
            # machine markers the graph routes on, so this turn opts out explicitly.
            user_typed=False,
        )

    async def _load_file_choice_map(self, thread_id: str) -> dict[str, UUID]:
        """Mint-time ``filesel_N → uuid`` from session context (empty when absent)."""
        session = await self._session_service.get_session(thread_id=thread_id)
        if session is None or not isinstance(session.context, dict):
            return {}
        return FileChoiceCardPolicy.parse_choice_map(session.context.get(HITL_FILE_CHOICE_MAP_KEY))

    async def _chosen_attachments(
        self,
        *,
        action_ids: tuple[str, ...],
        card: HITLCardView,
        thread_id: str,
        user_id: str | None,
    ) -> list[UUID]:
        """Map one or more file-choice options to owner-scoped attachment ids."""
        choice_map = await self._load_file_choice_map(thread_id)
        if any(FileChoiceCardPolicy.is_all_files(action_id) for action_id in action_ids):
            # Whole-set: every mint-mapped file on the card (explicit uploads on resume).
            mapped = FileChoiceCardPolicy.ordered_map_ids(choice_map)
            if mapped:
                return mapped
            return await self._resolve_card_file_options(
                card=card,
                thread_id=thread_id,
                user_id=user_id,
            )
        if any(
            FileChoiceCardPolicy.is_none_selected(action_id) or FileChoiceCardPolicy.is_cancel(action_id)
            for action_id in action_ids
        ):
            # Empty selection or cancel: resume without attachments (clarify, no fences).
            return []
        resolved: list[UUID] = []
        for action_id in action_ids:
            if action_id in choice_map:
                attachment_id = choice_map[action_id]
                if attachment_id not in resolved:
                    resolved.append(attachment_id)
                    await write_audit(
                        conversation_id=thread_id,
                        event="hitl_file_choice",
                        metadata={
                            "action_id": action_id,
                            "attachment_id": str(attachment_id),
                            "reason": "choice_map",
                        },
                    )
                continue
            label = next((option.label for option in card.options if option.action_id == action_id), "")
            maybe_attachment_id = await self._chosen_attachment(
                action_id=action_id,
                label=label,
                thread_id=thread_id,
                user_id=user_id,
            )
            if maybe_attachment_id is not None and maybe_attachment_id not in resolved:
                resolved.append(maybe_attachment_id)
        return resolved

    async def _resolve_card_file_options(
        self,
        *,
        card: HITLCardView,
        thread_id: str,
        user_id: str | None,
    ) -> list[UUID]:
        """Fallback for ``filesel_all`` when the mint map is missing: resolve each file option."""
        resolved: list[UUID] = []
        for option in card.options:
            action_id = option.action_id
            if not FileChoiceCardPolicy.is_file_choice(action_id):
                continue
            if (
                FileChoiceCardPolicy.is_all_files(action_id)
                or FileChoiceCardPolicy.is_none_selected(action_id)
                or FileChoiceCardPolicy.is_cancel(action_id)
            ):
                continue
            attachment_id = await self._chosen_attachment(
                action_id=action_id,
                label=option.label,
                thread_id=thread_id,
                user_id=user_id,
            )
            if attachment_id is not None and attachment_id not in resolved:
                resolved.append(attachment_id)
        return resolved

    async def _chosen_attachment(
        self,
        *,
        action_id: str,
        label: str,
        thread_id: str,
        user_id: str | None,
    ) -> UUID | None:
        """Map a file-choice card option back to one owner-scoped attachment id.

        The card carries the user's own filename, not an id: the id is resolved here
        from the thread's rows (deterministic, 070). A card that is not ours, or a
        file deleted between mint and click, yields ``None`` — the turn then runs the
        ordinary fail-closed path instead of reading a guessed file.
        """
        if not FileChoiceCardPolicy.is_file_choice(action_id):
            return None
        if FileChoiceCardPolicy.is_all_files(action_id):
            return None
        if FileChoiceCardPolicy.is_none_selected(action_id) or FileChoiceCardPolicy.is_cancel(action_id):
            return None
        resolver = self._file_reference_resolver
        if resolver is None or not (user_id or "").strip():
            logger.warning(
                "hitl.file_choice_unresolved",
                thread_id=thread_id,
                reason="resolver_unavailable",
                action_id=action_id,
            )
            return None
        resolution = await resolver.resolve_explicit(
            user_id=user_id or "",
            thread_id=thread_id,
            filename=label,
        )
        if resolution.status != "resolved" or resolution.attachment_id is None:
            logger.info(
                "hitl.file_choice_unresolved",
                thread_id=thread_id,
                reason=resolution.reason,
                status=resolution.status,
                action_id=action_id,
            )
            return None
        await write_audit(
            conversation_id=thread_id,
            event="hitl_file_choice",
            metadata={"action_id": action_id, "attachment_id": str(resolution.attachment_id), "reason": resolution.reason},
        )
        return resolution.attachment_id

    async def acknowledge_quality_approve(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        is_admin: bool = False,
        content_sha256: str | None = None,
    ) -> None:
        """Approve quality HITL: keep answer, clear revision counters, record content digest."""
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=False,
        )
        digest = (content_sha256 or "").strip()
        context_patch: dict[str, object] = {
            "last_operation": "quality_approve",
            "requires_review": False,
            "quality_revision_count": "0",
        }
        if digest:
            context_patch["approved_content_sha256"] = digest[:64]
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch=context_patch,
            status="active",
        )
        await write_audit(
            conversation_id=thread_id,
            event="quality_hitl_approved",
            metadata={"content_sha256": digest[:64]} if digest else {},
        )

    async def revise_after_quality_reject(
        self,
        *,
        thread_id: str,
        task_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
        is_admin: bool = False,
        feedback: str | None = None,
    ) -> FinalizedTurn:
        """Re-run graph with critic/human reject feedback (no new user turn)."""
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=False,
        )
        await self._kill_switch.assert_clear(conversation_id=thread_id)
        session = await self._session_service.get_session(thread_id=thread_id)
        context = dict(session.context) if session is not None and isinstance(session.context, dict) else {}
        text = await self._graph_runner.resolve_revision_user_text(thread_id=thread_id, context=context)
        if not text:
            from palatium_ai.domain.hitl.copy import HitlCopyPolicy

            locale = await self._session_response_locale(thread_id=thread_id)
            return FinalizedTurn(
                result=_refusal_result(
                    task_id=task_id,
                    locale=locale,
                    copy=HitlCopyPolicy.revision_source_missing(locale=locale),
                    error_code="revision_source_missing",
                )
            )

        try:
            revision_count = int(str(context.get("quality_revision_count") or "0"))
        except ValueError:
            revision_count = 0
        if revision_count >= max_quality_revisions():
            from palatium_ai.domain.hitl.copy import HitlCopyPolicy

            limit = max_quality_revisions()
            locale = await self._session_response_locale(thread_id=thread_id)
            return FinalizedTurn(
                result=_refusal_result(
                    task_id=task_id,
                    locale=locale,
                    copy=HitlCopyPolicy.revision_limit_reached(locale=locale, limit=limit),
                    error_code="revision_limit_reached",
                )
            )

        critic_summary = str(context.get("last_critic_summary") or "").strip()
        # The human's own words win over the critic: they saw the answer the critic did not.
        # Without this channel «Переработать» re-ran the graph with no new information and
        # produced the same answer — the live 2026-11-23 "the card gives me no choice" defect.
        human_feedback = (feedback or "").strip()
        feedback_text = (
            human_feedback
            or critic_summary
            or (
                "Human rejected the previous answer. Produce a corrected response using "
                "dialog sources; do not claim missing source text when prior user content exists."
            )
        )
        budget_key = tenant_budget_key(user_id=user_id, org_id=org_id, thread_id=thread_id)
        await self._cost_budget.assert_daily_allows_turn(tenant_key=budget_key)
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={
                "last_operation": "quality_revise",
                "quality_revision_count": str(revision_count + 1),
            },
        )

        revision_task_id = f"{task_id}-rev{revision_count + 1}"
        final_state = await self._graph_runner.run_graph(
            text=text,
            thread_id=thread_id,
            task_id=revision_task_id,
            user_id=user_id,
            org_id=org_id,
            tenant_key=budget_key,
            revision_feedback=feedback_text,
            exclude_trailing_user=False,
        )
        interrupted = extract_interrupt(final_state)
        if interrupted is not None:
            return FinalizedTurn(
                result=await self.finalize_tool_interrupt(
                    interrupt_payload=interrupted,
                    thread_id=thread_id,
                    task_id=revision_task_id,
                    user_id=user_id,
                    org_id=org_id,
                )
            )
        return await self._graph_runner.finalize_formatted_state(
            final_state,
            text=text,
            thread_id=thread_id,
            task_id=revision_task_id,
            user_id=user_id,
            org_id=org_id,
            operation="quality_revise",
        )

    async def resume_after_tool_approval(
        self,
        *,
        thread_id: str,
        task_id: str,
        action_id: str,
        card_id: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        is_admin: bool = False,
    ) -> FinalizedTurn | None:
        """Resume a graph paused on mcp_tool_approval after HITL resolve.

        Returns ``None`` when the checkpoint has no pending interrupt (e.g. a
        minted approval card with no Researcher pause) — resolve still stands.
        ``card_id`` is forwarded in the resume payload so write tools can use it
        as ``idempotency_key`` (EDMS archive and other schema-declared keys).
        """
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=False,
        )
        await self._kill_switch.assert_clear(conversation_id=thread_id)
        config = build_graph_run_config(thread_id=thread_id, task_id=task_id)
        try:
            snapshot = await self._graph_runner.graph.aget_state(config)
        except ValueError as exc:
            # Missing checkpoint_ns / no prior interrupt for this task — resolve stands alone.
            logger.info(
                "agent.turn.resume_skipped",
                thread_id=thread_id,
                task_id=task_id,
                action_id=action_id,
                reason="checkpoint_unavailable",
                detail=str(exc),
            )
            return None
        if not snapshot_awaits_resume(snapshot):
            logger.info(
                "agent.turn.resume_skipped",
                thread_id=thread_id,
                task_id=task_id,
                action_id=action_id,
                reason="no_pending_interrupt",
            )
            return None
        resume_payload: dict[str, object] = {"action_id": action_id}
        if isinstance(card_id, str) and card_id.strip():
            resume_payload["card_id"] = card_id.strip()
        with (
            turn_hop_timings(budget_ms=self._graph_runner.turn_hop_budget_ms) as hops,
            turn_token_usage() as tokens,
            turn_tool_ledger_scope(),
        ):
            final_state = cast(
                "AgentGraphState",
                await self._graph_runner.graph.ainvoke(
                    Command(resume=resume_payload),
                    config=config,
                ),
            )
            hop_fields = hops.budget_status(self._graph_runner.turn_hop_budget_ms)
            token_fields = tokens.as_log_fields()
            logger.info(
                "agent.turn.hops",
                thread_id=thread_id,
                task_id=task_id,
                resume=True,
                **hop_fields,
                **token_fields,
            )

        interrupted = extract_interrupt(final_state)
        if interrupted is not None:
            return FinalizedTurn(
                result=await self.finalize_tool_interrupt(
                    interrupt_payload=interrupted,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=user_id,
                    org_id=org_id,
                )
            )

        formatted = final_state.get("formatted")
        if not isinstance(formatted, FormatterTaskResult):
            from palatium_ai.domain.hitl.copy import HitlCopyPolicy

            locale = await self._session_response_locale(thread_id=thread_id)
            return FinalizedTurn(
                result=_refusal_result(
                    task_id=task_id,
                    locale=locale,
                    copy=HitlCopyPolicy.answer_unavailable(locale=locale),
                    error_code="formatter_output_missing",
                    requires_review=True,
                )
            )

        from palatium_ai.application.orchestration import selectors as graph_selectors

        # One resolution of the answer-body form for this resumed turn (C2b): the log
        # line, the persisted payload and the caller's envelope read this value.
        resolved_response_shape = str(graph_selectors.resolved_response_shape(final_state))
        routing_intent = final_state.get("routing_intent")
        resolved_answer_source = (
            str(getattr(routing_intent, "answer_source", "none") or "none") if routing_intent is not None else "none"
        )
        resolved_clarify_answer_source = (
            bool(getattr(routing_intent, "clarify_answer_source", False)) if routing_intent is not None else False
        )
        resolved_attachment_scope = str(graph_selectors.resolved_attachment_scope(final_state))

        formatted = await self.attach_hitl_cards(
            formatted,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            response_shape=resolved_response_shape,
        )
        self._graph_runner._emit_turn_trace(
            final_state,
            formatted,
            text="",
            thread_id=thread_id,
            task_id=task_id,
        )
        # W7b: a resumed turn that re-answers a rejected document is a revision; a plain
        # choice resume is a new document (RevisionPolicy). One computation feeds both the
        # persisted payload and the caller, so live and hydrated turns never disagree.
        revision = turn_revision(formatted, final_state)
        if self._dialog_turn_store is not None and not is_turn_persistence_suppressed():
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(formatted),
                task_id=task_id,
                payload=assistant_turn_payload(
                    formatted,
                    revision=revision,
                    response_shape=resolved_response_shape,
                    answer_source=resolved_answer_source,
                    clarify_answer_source=resolved_clarify_answer_source,
                    attachment_scope=resolved_attachment_scope,
                ),
            )
        await self._graph_runner.refresh_scratchpad(thread_id=thread_id, user_id=user_id)
        pinned_locale = formatted.output.locale if formatted.output is not None else "und"
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={
                "last_operation": "process_resume",
                "last_task_id": task_id,
                "last_status": formatted.status,
                "requires_review": formatted.requires_review,
                "last_response_preview": response_preview(formatted),
                "hitl_card_ids": ",".join(card.card_id for card in formatted.hitl_cards),
                "pending_tool_approval": "",
                "response_locale": pinned_locale,
            },
            status="needs_review" if formatted.requires_review else "active",
        )
        await write_audit(
            conversation_id=thread_id,
            event="intent_process_resumed",
            metadata={
                "status": formatted.status,
                "action_id": action_id,
                "requires_review": str(formatted.requires_review),
            },
        )
        if formatted.status == "success":
            # Resume after an approved card is substantive, but the resulting turn still
            # goes through the same admission rule (060): "спасибо" stays free.
            await enqueue_turn_extract(
                self._consolidation,
                final_state,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
            )
        return FinalizedTurn(
            result=formatted,
            revision=revision,
            response_shape=resolved_response_shape,
            answer_source=resolved_answer_source,
            clarify_answer_source=resolved_clarify_answer_source,
            attachment_scope=resolved_attachment_scope,
        )

    async def system_deny_tool_interrupt(
        self,
        *,
        thread_id: str,
        task_id: str,
        card_id: str,
        reason: str,
    ) -> None:
        """Best-effort Command(resume=reject) without ownership/kill-switch gates.

        Used after TTL auto-reject / dead_letter / resolve-then-resume failure so an
        mcp_tool_approval interrupt cannot hang while the card is already terminal.
        """
        config = build_graph_run_config(thread_id=thread_id, task_id=task_id)
        try:
            snapshot = await self._graph_runner.graph.aget_state(config)
        except ValueError as exc:
            logger.info(
                "agent.turn.system_deny_skipped",
                thread_id=thread_id,
                task_id=task_id,
                card_id=card_id,
                reason="checkpoint_unavailable",
                detail=str(exc),
            )
            return
        if not snapshot_awaits_resume(snapshot):
            logger.info(
                "agent.turn.system_deny_skipped",
                thread_id=thread_id,
                task_id=task_id,
                card_id=card_id,
                reason="no_pending_interrupt",
            )
            return
        await self._graph_runner.graph.ainvoke(
            Command(resume={"action_id": "reject"}),
            config=config,
        )
        await self._session_service.touch_session(
            thread_id=thread_id,
            context_patch={
                "last_operation": "system_deny_tool_interrupt",
                "last_task_id": task_id,
                "pending_tool_approval": "",
                "last_status": "auto_rejected",
            },
            status="needs_review",
        )
        await write_audit(
            conversation_id=thread_id,
            event="hitl_tool_interrupt_system_deny",
            metadata={
                "card_id": card_id,
                "task_id": task_id,
                "reason": reason[:256],
                "action_id": "reject",
            },
        )
        agent_metrics.record_human_escalation("hitl_tool_interrupt_system_deny")

    async def finalize_tool_interrupt(
        self,
        *,
        interrupt_payload: dict[str, object],
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None = None,
    ) -> FormatterTaskResult:
        """Create MCP tool-approval HITL card and return a paused turn response."""
        server_name = str(interrupt_payload.get("server_name") or "unknown")
        tool_name = str(interrupt_payload.get("tool_name") or "unknown")
        side_effect = str(interrupt_payload.get("side_effect") or "unknown")
        risk_tier = str(interrupt_payload.get("risk_tier") or "medium")
        arguments = interrupt_payload.get("arguments")
        preview = argument_preview(arguments)
        irreversible = bool(interrupt_payload.get("irreversible"))
        ttl_seconds = clamp_ttl_seconds(5 * 60) if irreversible else None
        tier_literal: Literal["low", "medium", "high"] = (
            cast("Literal['low', 'medium', 'high']", risk_tier) if risk_tier in {"low", "medium", "high"} else "medium"
        )
        try:
            locale = await self._session_response_locale(thread_id=thread_id)
            card = await self._hitl_service.create_tool_approval_card(
                thread_id=thread_id,
                task_id=task_id,
                server_name=server_name,
                tool_name=tool_name,
                side_effect=side_effect,
                risk_score=risk_score_for_tier(tier_literal),
                argument_preview=preview,
                owner_user_id=user_id,
                org_id=org_id,
                ttl_seconds=ttl_seconds,
                locale=locale,
            )
        except HitlInvalidActionError as exc:
            logger.warning(
                "agent.turn.tool_approval_refused",
                thread_id=thread_id,
                task_id=task_id,
                server=server_name,
                tool=tool_name,
                reason=str(exc),
            )
            locale = await self._session_response_locale(thread_id=thread_id)
            from palatium_ai.domain.hitl.copy import HitlCopyPolicy

            unavailable = HitlCopyPolicy.tool_approval_unavailable(locale=locale)
            return FormatterTaskResult(
                task_id=task_id,
                agent_role="formatter",
                status="failure",
                confidence=0.0,
                requires_review=True,
                output=ContentDocument(
                    locale=locale,
                    title=unavailable.title,
                    blocks=(
                        HeadingBlock(level=2, text=unavailable.heading, icon="shield"),
                        ParagraphBlock(text=unavailable.body),
                    ),
                    meta=DocumentMeta(confidence=0.0, requires_review=True, source_refs=()),
                ),
                hitl_cards=(),
                error="tool_approval_refused",
            )
        from palatium_ai.domain.hitl.copy import HitlCopyPolicy

        paused = HitlCopyPolicy.tool_paused(
            locale=locale,
            server_name=server_name,
            tool_name=tool_name,
            side_effect=side_effect,
        )
        document = ContentDocument(
            locale=locale,
            title=paused.title,
            blocks=(
                HeadingBlock(level=2, text=paused.heading, icon="shield"),
                ParagraphBlock(text=paused.body),
            ),
            meta=DocumentMeta(confidence=0.0, requires_review=True, source_refs=()),
        )
        result = FormatterTaskResult(
            task_id=task_id,
            agent_role="formatter",
            status="partial",
            confidence=0.0,
            requires_review=True,
            output=document,
            hitl_cards=(card,),
            error=None,
        )
        if self._dialog_turn_store is not None and not is_turn_persistence_suppressed():
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(result),
                task_id=task_id,
                payload=assistant_turn_payload(result),
            )
        await self._graph_runner.refresh_scratchpad(thread_id=thread_id, user_id=user_id)
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={
                "last_operation": "process",
                "last_task_id": task_id,
                "last_status": "partial",
                "requires_review": True,
                "pending_tool_approval": "1",
                "hitl_card_ids": card.card_id,
                "last_response_preview": response_preview(result),
            },
            status="needs_review",
        )
        await write_audit(
            conversation_id=thread_id,
            event="mcp_tool_interrupt",
            metadata={
                "server_name": server_name,
                "tool_name": tool_name,
                "side_effect": side_effect,
                "card_id": card.card_id,
            },
        )
        return result

    async def attach_hitl_cards(
        self,
        formatted: FormatterTaskResult,
        *,
        thread_id: str,
        task_id: str,
        selected_strategy: str | None = None,
        task_kind: str | None = None,
        requires_user_choice: bool = False,
        underspecification_kind: str = "none",
        user_text: str | None = None,
        prior_context: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        has_turn_attachments: bool = False,
        dialog: DialogTurnWindow | None = None,
        file_reference: str = "none",
        execution_error: str | None = None,
        response_shape: str | None = None,
        clarify_answer_source: bool = False,
        answer_source: str = "none",
        has_thread_files: bool = False,
    ) -> FormatterTaskResult:
        """Сервер создаёт HITL-карточки; LLM actions не являются источником истины.

        ``user_text`` must be the current turn's ask; ``prior_context`` reaches the
        option synthesizer only when it comes from the latest exchange in ``dialog``.

        A failed thread-file re-read (``file_reference=thread_file`` +
        ``execution_error=attachment_reference_unresolved``) is upgraded from a plain
        refusal to a card of the thread's actual files, so the user picks one
        deterministically instead of retyping a name (055, 070).

        ``clarify_answer_source`` (ADR 0032 W4): medium corpus vs uploads → source
        card (СЭД / files / knowledge), never Select files.
        """
        from palatium_ai.application.services.interaction_assembler import (
            InteractionAssembler,
            interaction_plan_log_fields,
        )
        from palatium_ai.domain.content import parse_content_document

        if formatted.output is None:
            # No draft to review: this is a pipeline failure, not a human wait (020 cards, not spinner).
            error = formatted.error or "formatter_output_missing"
            status = formatted.status if formatted.status == "failure" else "failure"
            return formatted.model_copy(
                update={
                    "hitl_cards": (),
                    "requires_review": False,
                    "status": status,
                    "error": error,
                }
            )

        document: ContentDocument = formatted.output
        # Heal degraded block types after LangGraph/checkpointer serde.
        document = parse_content_document(document.model_dump(mode="json"))
        document = await self._apply_pending_file_choice_dismiss_notice(
            document,
            thread_id=thread_id,
            user_id=user_id,
            user_text=user_text or "",
        )
        formatted = formatted.model_copy(update={"output": document})

        file_card: HITLCardView | None = None
        # Source-world clarify preempts local file Select (W4).
        if clarify_answer_source:
            minted_source = await self._mint_source_choice_card(
                document=document,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
                answer_source=answer_source,
                has_thread_files=has_thread_files or has_turn_attachments,
            )
            if minted_source is not None:
                file_card, document = minted_source
                formatted = formatted.model_copy(update={"output": document})
        reminted = (
            None
            if file_card is not None
            else await self._mint_reoffer_file_choice_card(
                document=document,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
            )
        )
        if reminted is not None:
            file_card, document = reminted
            formatted = formatted.model_copy(update={"output": document})
        if file_card is None:
            minted = await self._mint_file_choice_card(
                document=document,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
                file_reference=file_reference,
                execution_error=execution_error,
                hint_text=user_text or "",
            )
            if minted is not None:
                file_card, document = minted
                formatted = formatted.model_copy(update={"output": document})

        assembled = InteractionAssembler.assemble(
            document,
            requires_review=formatted.requires_review,
            selected_strategy=selected_strategy,
            task_kind=task_kind,
            requires_user_choice=requires_user_choice,
            has_turn_attachments=has_turn_attachments,
            response_shape=response_shape,
        )
        document, formatted, assembled = await self._maybe_synthesize_choice_options(
            document=document,
            formatted=formatted,
            assembled=assembled,
            thread_id=thread_id,
            task_id=task_id,
            selected_strategy=selected_strategy,
            task_kind=task_kind,
            requires_user_choice=requires_user_choice,
            underspecification_kind=underspecification_kind,
            user_text=user_text,
            prior_context=prior_context,
            has_turn_attachments=has_turn_attachments,
            dialog=dialog,
            response_shape=response_shape,
        )

        logger.info(
            "hitl.interaction_plan",
            thread_id=thread_id,
            task_id=task_id,
            task_kind=task_kind,
            selected_strategy=selected_strategy,
            requires_user_choice=requires_user_choice,
            underspecification_kind=underspecification_kind,
            **interaction_plan_log_fields(assembled),
        )
        if assembled.invalid:
            return await self._fail_invalid_formatter_output(
                formatted=formatted,
                assembled=assembled,
                thread_id=thread_id,
                task_id=task_id,
                task_kind=task_kind,
                selected_strategy=selected_strategy,
                underspecification_kind=underspecification_kind,
            )

        plan = assembled.plan
        if assembled.document is not None:
            document = assembled.document

        soft = self._deliver_soft_clarify_without_options(
            formatted,
            document,
            plan,
            task_kind=task_kind,
            has_attachments=has_turn_attachments,
            has_prior=bool((prior_context or "").strip()),
        )
        if soft is not None:
            return soft

        cards = await self._mint_cards_for_plan(
            document=document,
            plan=plan,
            file_card=file_card,
            formatted=formatted,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
        )
        # P9 6.1 (owner decision 7), trace only: why a review card was or was not offered,
        # and how many cards of each purpose the turn actually minted. No branch reads it.
        logger.info(
            "hitl.cards_minted",
            thread_id=thread_id,
            task_id=task_id,
            cards_total=len(cards),
            cards_by_purpose=_cards_by_purpose(cards),
            review_card_reason=plan.reason,
            review_card_minted=any(card.purpose == "quality_review" for card in cards),
        )

        # Delivered cards/document clear any prior machine error (e.g. soft clarify
        # recovered by synthesis) so the UI never shows formatter_output_invalid
        # next to a usable HITL picker.
        return formatted.model_copy(
            update={
                "output": document,
                "hitl_cards": tuple(cards),
                "status": "success" if cards or document.blocks else formatted.status,
                "error": None if cards or document.blocks else formatted.error,
            }
        )

    async def _maybe_synthesize_choice_options(
        self,
        *,
        document: ContentDocument,
        formatted: FormatterTaskResult,
        assembled: AssembledInteraction,
        thread_id: str,
        task_id: str,
        selected_strategy: str | None,
        task_kind: str | None,
        requires_user_choice: bool,
        underspecification_kind: str,
        user_text: str | None,
        prior_context: str | None,
        has_turn_attachments: bool,
        dialog: DialogTurnWindow | None,
        response_shape: str | None,
    ) -> tuple[ContentDocument, FormatterTaskResult, AssembledInteraction]:
        """Fill missing exclusive options via LLM synthesis when the policy asks."""
        from palatium_ai.application.services.interaction_assembler import InteractionAssembler
        from palatium_ai.domain.hitl.option_synthesis import DiscreteChoiceSynthesisPolicy

        if not (
            DiscreteChoiceSynthesisPolicy.needs_synthesis(
                requires_user_choice=requires_user_choice,
                underspecification_kind=underspecification_kind,
                plan=assembled.plan,
                has_turn_attachments=has_turn_attachments,
            )
            and self._option_synthesizer is not None
            and user_text
        ):
            return document, formatted, assembled

        fresh_prior = DiscreteChoiceSynthesisPolicy.fresh_prior(prior_context, dialog)
        synthesis = await self._option_synthesizer.synthesize(
            user_text=user_text,
            prior_context=fresh_prior,
            response_locale=document.locale,
        )
        logger.info(
            "hitl.option_synthesis",
            thread_id=thread_id,
            task_id=task_id,
            options=len(synthesis.actions),
            underspecification_kind=underspecification_kind,
            stale_choices=bool((prior_context or "").strip()) and fresh_prior is None,
        )
        if not synthesis.actions:
            return document, formatted, assembled
        # A label that was only our protocol markup names no option (V1/S4): the policy
        # drops it, and a menu left with fewer than two choices is not a choice — the turn
        # degrades to the document it already has instead of raising from the policy.
        usable_actions = DiscreteChoiceSynthesisPolicy.usable_actions(synthesis.actions)
        if len(usable_actions) < 2:
            logger.warning(
                "hitl.option_synthesis.unusable_labels",
                thread_id=thread_id,
                task_id=task_id,
                options=len(synthesis.actions),
            )
            return document, formatted, assembled

        document = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
            document,
            usable_actions,
            framing_text=synthesis.framing,
            locale=document.locale,
        )
        formatted = formatted.model_copy(update={"output": document})
        reassembled = InteractionAssembler.assemble(
            document,
            requires_review=formatted.requires_review,
            selected_strategy=selected_strategy,
            task_kind=task_kind,
            requires_user_choice=True,
            has_turn_attachments=has_turn_attachments,
            response_shape=response_shape,
        )
        return document, formatted, reassembled

    async def _fail_invalid_formatter_output(
        self,
        *,
        formatted: FormatterTaskResult,
        assembled: AssembledInteraction,
        thread_id: str,
        task_id: str,
        task_kind: str | None,
        selected_strategy: str | None,
        underspecification_kind: str,
    ) -> FormatterTaskResult:
        """Audit + fail-closed when structural exclusive menu could not be minted."""
        agent_metrics.record_hitl_deny("formatter_output_invalid")
        await write_audit(
            conversation_id=thread_id,
            event="hitl_formatter_output_invalid",
            metadata={
                "task_id": task_id,
                "task_kind": task_kind or "",
                "selected_strategy": str(selected_strategy or ""),
                "menu_shaped": str(assembled.plan.menu_shaped),
                "promoted_from": assembled.plan.promoted_from,
                "force_structural": str(assembled.plan.force_structural),
                "underspecification_kind": underspecification_kind,
            },
        )
        return formatted.model_copy(
            update={
                "status": "failure",
                "error": "formatter_output_invalid",
                "requires_review": True,
                "hitl_cards": (),
                "confidence": min(formatted.confidence, 0.0),
            }
        )

    @staticmethod
    def _deliver_soft_clarify_without_options(
        formatted: FormatterTaskResult,
        document: ContentDocument,
        plan: HitlCardPlan,
        *,
        task_kind: str | None = None,
        has_attachments: bool = False,
        has_prior: bool = False,
    ) -> FormatterTaskResult | None:
        """Synthesis could not fill a soft clarify — disposition by SoftClarifyPolicy.

        Answerable asks (knowledge + attachments/prior) must not ship as a successful
        open clarify ask; they deliver as non-interactive prose (partial) so the
        client does not treat a missing menu as a finished clarification (055).
        """
        from palatium_ai.domain.policies.soft_clarify import SoftClarifyPolicy

        if plan.reason != "choice_options_missing" or plan.choice_actions:
            return None
        document = document.model_copy(
            update={
                "actions": (),
                "meta": document.meta.model_copy(update={"interaction": "none"}),
            }
        )
        answerable = SoftClarifyPolicy.prefer_answer_path(
            task_kind=task_kind,
            has_attachments=has_attachments,
            has_prior=has_prior,
        )
        if answerable:
            return formatted.model_copy(
                update={
                    "output": document,
                    "hitl_cards": (),
                    "status": "partial",
                    "error": None,
                    "requires_review": False,
                }
            )
        return formatted.model_copy(
            update={
                "output": document,
                "hitl_cards": (),
                "status": "success",
                "error": None,
                "requires_review": False,
            }
        )

    async def _mint_cards_for_plan(
        self,
        *,
        document: ContentDocument,
        plan: HitlCardPlan,
        file_card: HITLCardView | None,
        formatted: FormatterTaskResult,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
    ) -> list[HITLCardView]:
        """Mint choice and/or quality-review cards for an assembled plan."""
        cards: list[HITLCardView] = []

        if file_card is not None:
            # Grounded card wins over a generic menu: its options are real files,
            # never LLM-synthesized labels (070).
            cards.append(file_card)
        elif plan.choice_actions:
            choice = await self._hitl_service.create_choice_card(
                thread_id=thread_id,
                task_id=task_id,
                title=(document.title or "").strip(),
                body=None,
                actions=plan.choice_actions,
                owner_user_id=user_id,
                org_id=org_id,
                locale=document.locale,
                prose_hint=document.plain_text(limit=400),
            )
            cards.append(choice)
            # A2 shadow gate (ADR-0014): count, never act. ``plan`` is the assembled plan
            # this turn actually minted from, so one increment per minted turn (the
            # ``_mint_cards_for_plan`` call site is reached once per turn).
            agent_metrics.record_hitl_choice_cards(promoted_from=plan.promoted_from)

        # W10.1 P2 (choice A): a file-choice clarification must preempt the quality
        # review card. Showing both at once made users confirm a draft before picking
        # the file the draft was about (020 — one interactive decision per turn).
        if plan.mint_quality_review and file_card is None:
            cards.append(
                await self._hitl_service.create_review_card(
                    thread_id=thread_id,
                    task_id=task_id,
                    document=document,
                    confidence=formatted.confidence,
                    owner_user_id=user_id,
                    org_id=org_id,
                )
            )
        return cards

    async def _apply_pending_file_choice_dismiss_notice(
        self,
        document: ContentDocument,
        *,
        thread_id: str,
        user_id: str | None,
        user_text: str,
    ) -> ContentDocument:
        """Prepend a callout when an unanswered file choice was cancelled by a new ask."""
        from palatium_ai.domain.hitl.copy import HitlCopyPolicy

        session = await self._session_service.get_session(thread_id=thread_id)
        if session is None or not isinstance(session.context, dict):
            return document
        raw = session.context.get(HITL_FILE_CHOICE_DISMISSED_N_KEY)
        if raw is None or str(raw).strip() == "":
            return document
        try:
            file_count = int(str(raw).strip())
        except ValueError:
            file_count = 0
        dismiss_reason = str(session.context.get(HITL_FILE_CHOICE_DISMISS_REASON_KEY) or "").strip() or None
        body = HitlCopyPolicy.pending_file_choice_dismissed(
            locale=document.locale,
            file_count=file_count,
            prose_hint=user_text,
            reason=dismiss_reason,
        )
        notice = CalloutBlock(type="callout", tone="info", icon="info", body=body)
        updated = document.model_copy(update={"blocks": (notice, *document.blocks)})
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={HITL_FILE_CHOICE_DISMISSED_N_KEY: "", HITL_FILE_CHOICE_DISMISS_REASON_KEY: ""},
            status="active",
        )
        logger.info(
            "pending_file_choice.dismiss_notice",
            thread_id=thread_id,
            file_count=file_count,
        )
        return updated

    async def _mint_reoffer_file_choice_card(
        self,
        *,
        document: ContentDocument,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
    ) -> tuple[HITLCardView, ContentDocument] | None:
        """Remint the open file-choice card when expiry decided ``reoffer``."""
        session = await self._session_service.get_session(thread_id=thread_id)
        if session is None or not isinstance(session.context, dict):
            return None
        if str(session.context.get(HITL_FILE_CHOICE_REOFFER_KEY) or "").strip() != "1":
            return None
        state = project_turn_state(
            session,
            thread_id=thread_id,
            policy_version=shipped_policy_version(),
        )
        pending = state.pending_file_choice
        if pending is None or not FileChoiceCardPolicy.mintable(pending.names):
            await self._session_service.touch_session(
                thread_id=thread_id,
                user_id=user_id,
                context_patch={HITL_FILE_CHOICE_REOFFER_KEY: ""},
                status="active",
            )
            return None
        delivered = await self._deliver_named_file_choice_card(
            document=document,
            names=pending.names,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            reason="pending_reoffer",
        )
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={HITL_FILE_CHOICE_REOFFER_KEY: ""},
            status="active",
        )
        return delivered

    async def _mint_source_choice_card(
        self,
        *,
        document: ContentDocument,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        answer_source: str,
        has_thread_files: bool,
    ) -> tuple[HITLCardView, ContentDocument] | None:
        """Mint closed-world source card (СЭД / uploads / knowledge) — ADR 0032 W4."""
        from palatium_ai.domain.hitl.option_synthesis import DiscreteChoiceSynthesisPolicy
        from palatium_ai.domain.hitl.source_choice import SourceChoiceCardPolicy
        from palatium_ai.domain.types.axes import ANSWER_SOURCES, AnswerSource

        suggested: AnswerSource = answer_source if answer_source in ANSWER_SOURCES else "edms_corpus"
        actions = SourceChoiceCardPolicy.build_actions(
            suggested=suggested,
            has_thread_files=has_thread_files,
            edms_available=True,
        )
        if len(actions) < 2:
            return None
        try:
            card = await self._hitl_service.create_choice_card(
                thread_id=thread_id,
                task_id=task_id,
                title=SourceChoiceCardPolicy.card_title(locale=document.locale),
                body=None,
                actions=actions,
                owner_user_id=user_id,
                org_id=org_id,
                locale=document.locale,
                prose_hint=document.plain_text(limit=400),
            )
        except Exception:
            logger.warning(
                "hitl.source_choice_card_failed",
                thread_id=thread_id,
                task_id=task_id,
                exc_info=True,
            )
            return None
        merged = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
            document,
            actions,
            framing_text=SourceChoiceCardPolicy.framing(locale=document.locale),
            locale=document.locale,
        )
        logger.info(
            "hitl.source_choice_card",
            thread_id=thread_id,
            task_id=task_id,
            actions=len(actions),
            suggested=suggested,
        )
        agent_metrics.record_hitl_choice_cards(promoted_from="source")
        return card, merged

    async def _mint_file_choice_card(
        self,
        *,
        document: ContentDocument,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        file_reference: str,
        execution_error: str | None,
        hint_text: str = "",
    ) -> tuple[HITLCardView, ContentDocument] | None:
        """Upgrade an ambiguous re-read refusal into a card of the thread's files.

        Only a turn that *was* a thread-file re-read (``file_reference=thread_file``)
        and failed with ``attachment_reference_unresolved`` qualifies: the worker has
        already refused to guess, so the card asks the user instead (020, 055).

        ``hint_text`` is the user's ask: without it a name-subset ambiguous
        (``several_names_in_turn_text``) re-resolves as ``several_thread_files`` and
        the card wrongly lists every upload (W10.1 P0.3).
        """
        from palatium_ai.domain.agents.researcher import ATTACHMENT_REFERENCE_UNRESOLVED
        from palatium_ai.domain.policies.file_reference import FileReferencePolicy

        if file_reference != "thread_file" or execution_error != ATTACHMENT_REFERENCE_UNRESOLVED:
            return None
        resolver = self._file_reference_resolver
        if resolver is None or not (user_id or "").strip():
            return None
        resolution = await resolver.resolve(
            user_id=user_id or "",
            thread_id=thread_id,
            hint_text=hint_text,
            active_document_id=await self._active_document_id(thread_id),
        )
        if resolution.status != "ambiguous":
            # ``no_match`` means the ask named another document: offering this
            # thread's files would invite the wrong read (fail-closed, 020).
            return None
        # Evidence-first: a card is for identity ambiguity the ask *engaged*
        # (named subset, topical subset, or Continuity-kept singular/all →
        # several_thread_files). The set lives next to ``resolve`` so a new
        # ambiguity reason cannot become silently uncarded (055).
        if not FileReferencePolicy.is_file_choice(resolution):
            return None
        names = FileChoiceCardPolicy.distinct_names(resolution.candidates)
        if not FileChoiceCardPolicy.mintable(names):
            return None
        return await self._deliver_named_file_choice_card(
            document=document,
            names=names,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            reason=resolution.reason,
        )

    async def _deliver_named_file_choice_card(
        self,
        *,
        document: ContentDocument,
        names: tuple[str, ...],
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        reason: str,
    ) -> tuple[HITLCardView, ContentDocument] | None:
        """Create the interactive file card + framing + mint map (shared mint/reoffer)."""
        from palatium_ai.domain.hitl.option_synthesis import DiscreteChoiceSynthesisPolicy

        # Design: ambiguous thread-file card always offers «все файлы» and
        # selection_mode=multiple so the user can confirm a subset or the whole set
        # (SPEC-002 / alive / multi-select-files).
        actions = FileChoiceCardPolicy.build_actions(
            names,
            include_all=True,
            selection_mode="multiple",
        )
        choice_map = await self._build_file_choice_map(
            actions=actions,
            thread_id=thread_id,
            user_id=user_id or "",
        )
        # Create the card before framing merge: a failed mint must not leave
        # «несколько файлов» prose without an interactive file-card (020).
        try:
            card = await self._hitl_service.create_choice_card(
                thread_id=thread_id,
                task_id=task_id,
                title=(document.title or FileChoiceCardPolicy.card_title(selection_mode="multiple")).strip(),
                body=None,
                actions=actions,
                owner_user_id=user_id,
                org_id=org_id,
                locale=document.locale,
                prose_hint=document.plain_text(limit=400),
            )
        except Exception:
            logger.warning(
                "hitl.file_choice_card_failed",
                thread_id=thread_id,
                task_id=task_id,
                reason=reason,
                exc_info=True,
            )
            return None
        merged = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
            document,
            actions,
            framing_text=FileChoiceCardPolicy.framing(len(names), selection_mode="multiple"),
            locale=document.locale,
        )
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={HITL_FILE_CHOICE_MAP_KEY: FileChoiceCardPolicy.serialize_choice_map(choice_map)},
            status="active",
        )
        logger.info(
            "hitl.file_choice_card",
            thread_id=thread_id,
            task_id=task_id,
            files=len(names),
            actions=len(actions),
            mapped=len(choice_map),
            reason=reason,
        )
        return card, merged

    async def _build_file_choice_map(
        self,
        *,
        actions: Sequence[ActionSpec],
        thread_id: str,
        user_id: str,
    ) -> dict[str, UUID]:
        """Resolve each ``filesel_N`` label to an attachment id at mint time."""
        resolver = self._file_reference_resolver
        if resolver is None or not user_id.strip():
            return {}
        choice_map: dict[str, UUID] = {}
        for action in actions:
            action_id = action.action_id
            if not FileChoiceCardPolicy.is_file_choice(action_id):
                continue
            if (
                FileChoiceCardPolicy.is_all_files(action_id)
                or FileChoiceCardPolicy.is_none_selected(action_id)
                or FileChoiceCardPolicy.is_cancel(action_id)
            ):
                continue
            explicit = await resolver.resolve_explicit(
                user_id=user_id,
                thread_id=thread_id,
                filename=action.label,
            )
            if explicit.status == "resolved" and explicit.attachment_id is not None:
                choice_map[action_id] = explicit.attachment_id
        return choice_map

    async def _active_document_id(self, thread_id: str) -> UUID | None:
        """The dialog's current document from ``TurnState`` (``None`` = unset).

        Read through the single projection helper, so the card orders names by the same
        state the rest of the turn sees. A missing or broken state is ``None``, not an
        error: the card is still minted, just without the tie-break (055 fail-closed).
        """
        session = await self._session_service.get_session(thread_id=thread_id)
        state = project_turn_state(
            session,
            thread_id=thread_id,
            policy_version=shipped_policy_version(),
        )
        return state.active_document_id

    async def _session_response_locale(self, *, thread_id: str) -> str:
        """Sticky BCP-47 from session; falls back to last_user_text script signal."""
        session = await self._session_service.get_session(thread_id=thread_id)
        prior: str | None = None
        ui: str | None = None
        user_text = ""
        if session is not None and isinstance(session.context, dict):
            prior_raw = session.context.get("response_locale")
            ui_raw = session.context.get("ui_locale")
            text_raw = session.context.get("last_user_text")
            prior = prior_raw if isinstance(prior_raw, str) else None
            ui = ui_raw if isinstance(ui_raw, str) else None
            user_text = text_raw if isinstance(text_raw, str) else ""
        return ReplyLocalePolicy.resolve(
            user_text=user_text,
            prior_locale=prior,
            ui_locale=ui,
        )
