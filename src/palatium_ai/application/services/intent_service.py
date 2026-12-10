# src/palatium_ai/application/services/intent_service.py

"""Use case: классификация намерения через LangGraph + dialog memory."""

from __future__ import annotations

import asyncio

from collections.abc import AsyncGenerator, Sequence
from time import perf_counter
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4

from palatium_ai.application.orchestration.policy import shipped_policy_version
from palatium_ai.application.services.attachment_read_memo import turn_attachment_read_memo
from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_graph_runner import IntentGraphRunner
from palatium_ai.application.services.intent_hitl_flow import (
    IntentHitlFlow,
    max_quality_revisions,
)
from palatium_ai.application.services.intent_turn_helpers import (
    PENDING_ATTACHMENT_IDS_KEY,
    FinalizedTurn,
    assistant_turn_content as _assistant_turn_content,
    assistant_turn_payload as _assistant_turn_payload,
    derive_session_title as _derive_session_title,
    extract_interrupt as _extract_interrupt,
    parse_pending_attachment_ids,
    sanitize_turn_text as _sanitize_turn_text,
    serialize_pending_attachment_ids,
    snapshot_awaits_resume as _snapshot_awaits_resume,
    stream_result_frame,
    tenant_budget_key as _tenant_budget_key,
    write_audit as _write_audit,
)
from palatium_ai.application.services.kill_switch import KillSwitchService
from palatium_ai.application.services.response_cache_service import ResponseCacheService
from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
from palatium_ai.application.services.task_state_service import TaskStateService
from palatium_ai.application.services.turn_attached_skills import turn_attached_skills
from palatium_ai.application.services.turn_attachment_context import (
    TurnAttachmentContext,
    turn_attachment_context,
)
from palatium_ai.application.services.turn_file_reference_memo import turn_file_reference_memo
from palatium_ai.application.services.turn_persistence import turn_persistence_gate
from palatium_ai.application.services.turn_response_cache import (
    TurnResponseCacheContext,
    turn_response_cache,
)
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.application.services.turn_state_service import TurnStateService
from palatium_ai.application.services.turn_state_session_repo import (
    SessionContextTurnStateRepo,
    SessionServiceTurnStateStore,
    project_turn_state,
)
from palatium_ai.core.config.formatter import FormatterMode
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.formatter_rollout import resolve_formatter_mode
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.attachments.context import AttachmentTurnContext
from palatium_ai.domain.attachments.errors import AttachmentNotFoundError
from palatium_ai.domain.content import DocumentRevision
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.domain.mcp.tool_errors import SED_AUTH_CODES
from palatium_ai.domain.memory.replay import ReplayDecision, ReplayPlan
from palatium_ai.domain.memory.turns import attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy
from palatium_ai.domain.policies.link_safety import ProseMode
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.response_cache import ResponseCacheKeyPolicy
from palatium_ai.domain.policies.types import ComposerMode, StreamingContract
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.sessions.context_privacy import session_user_text_preview

_DEFAULT_DIALOG_WINDOW = 12

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from palatium_ai.application.orchestration.state import AgentGraphState
    from palatium_ai.application.services.answer_export_service import AnswerExportService
    from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
    from palatium_ai.application.services.attachment_service import AttachmentService
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.application.services.option_synthesizer import OptionSynthesizer
    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.application.services.vision_images import VisionImageService
    from palatium_ai.domain.graph.write_port import GraphWritePort
    from palatium_ai.domain.memory.ports import DialogTurnStore, MemoryPort
    from palatium_ai.domain.sessions.models import SessionRecord

logger = get_logger(__name__)


def _sed_auth_required_frame(
    final_state: AgentGraphState | None,
    *,
    task_id: str,
    thread_id: str,
) -> dict[str, Any] | None:
    """SSE frame that lets the widget heal an expired SED link (owner step 1.8).

    The answer still carries the localized "reconnect" copy — this frame is the machine
    signal next to it: which code failed and under which turn id the retry must be
    replayed, so the exchange-and-retry happens only for a fixable auth loss and only
    once (the client treats 403/429/502 as stop codes).
    """
    execution = final_state.get("execution") if final_state is not None else None
    code = getattr(execution, "error", None)
    if code not in SED_AUTH_CODES:
        return None
    return {
        "event": "auth_required",
        "code": str(code),
        "turn_id": task_id,
        "task_id": task_id,
        "thread_id": thread_id,
    }


__all__ = [
    "IntentService",
    "_assistant_turn_content",
    "_assistant_turn_payload",
    "_snapshot_awaits_resume",
    "max_quality_revisions",
]


class IntentService:
    """Оркестрирует классификацию намерений через StateGraph."""

    def __init__(
        self,
        graph: CompiledStateGraph[AgentGraphState],
        *,
        session_service: SessionService,
        hitl_service: HitlService,
        kill_switch: KillSwitchService | None = None,
        cost_budget: CostBudgetService | None = None,
        dialog_turn_store: DialogTurnStore | None = None,
        memory_port: MemoryPort | None = None,
        consolidation: MemoryExtractService | None = None,
        option_synthesizer: OptionSynthesizer | None = None,
        dialog_window_size: int = _DEFAULT_DIALOG_WINDOW,
        recall_min_confidence: float = 0.7,
        recall_max_items: int = 4,
        recall_max_chars: int = 800,
        contextualizer_dialog_max_chars: int = 6000,
        worker_summary_max_chars: int = 4000,
        mcp_tool_output_max_chars: int = 3000,
        turn_hop_budget_ms: int = 15_000,
        attachment_service: AttachmentService | None = None,
        response_cache: ResponseCacheService | None = None,
        graph_write: GraphWritePort | None = None,
        file_reference_resolver: AttachmentReferenceResolver | None = None,
        vision_images: VisionImageService | None = None,
        formatter_mode: FormatterMode = "legacy",
        formatter_rollout_pct: int = 0,
        origin_ceiling: bool = True,
        link_prose_mode: ProseMode = "enforce",
        answer_exporter: AnswerExportService | None = None,
    ) -> None:
        self._session_service = session_service
        self._hitl_service = hitl_service
        self._kill_switch = kill_switch or KillSwitchService()
        self._cost_budget = cost_budget or CostBudgetService()
        self._dialog_turn_store = dialog_turn_store
        self._memory_port = memory_port
        self._consolidation = consolidation
        self._option_synthesizer = option_synthesizer
        self._attachment_service = attachment_service
        # B2: the free-text answer to a file-choice card is resolved against the card's
        # own candidates. Absent resolver → the pending question simply expires.
        self._file_reference_resolver = file_reference_resolver
        self._response_cache = response_cache or ResponseCacheService(None, enabled=False)
        # The Formatter owns generation; the streaming contract is derived from the
        # same two-key rollout so the SSE layer can never disagree with the agent
        # about whether a document will paint itself (055: one contract, one decision).
        self._formatter_mode: FormatterMode = formatter_mode
        self._formatter_rollout_pct: int = formatter_rollout_pct

        self._graph_runner = IntentGraphRunner(
            graph,
            session_service=session_service,
            cost_budget=self._cost_budget,
            dialog_turn_store=dialog_turn_store,
            memory_port=memory_port,
            consolidation=consolidation,
            scratchpad=SessionScratchpadService(memory_port),
            dialog_window_size=dialog_window_size,
            recall_min_confidence=recall_min_confidence,
            recall_max_items=recall_max_items,
            recall_max_chars=recall_max_chars,
            contextualizer_dialog_max_chars=contextualizer_dialog_max_chars,
            worker_summary_max_chars=worker_summary_max_chars,
            mcp_tool_output_max_chars=mcp_tool_output_max_chars,
            turn_hop_budget_ms=turn_hop_budget_ms,
            graph_write=graph_write,
            file_reference_resolver=file_reference_resolver,
            vision_images=vision_images,
            origin_ceiling=origin_ceiling,
            link_prose_mode=link_prose_mode,
            answer_exporter=answer_exporter,
        )
        self._hitl_flow = IntentHitlFlow(
            graph_runner=self._graph_runner,
            session_service=session_service,
            hitl_service=hitl_service,
            kill_switch=self._kill_switch,
            cost_budget=self._cost_budget,
            process_turn=self.finalize_turn,
            dialog_turn_store=dialog_turn_store,
            consolidation=consolidation,
            option_synthesizer=option_synthesizer,
            file_reference_resolver=file_reference_resolver,
        )
        self._graph_runner.bind_attach_hitl_cards(self._hitl_flow.attach_hitl_cards)
        # State is read at turn start (graph runner) and written here exactly once, when
        # the turn is over (SPEC-002 §5): a node never persists the turn's document itself.
        policy_version = shipped_policy_version()
        session_turn_store = SessionServiceTurnStateStore(session_service)
        self._turn_state = TurnStateService(
            repo=SessionContextTurnStateRepo(
                sessions=session_turn_store,
                policy_version=policy_version,
            ),
            policy_version=policy_version,
        )
        self._task_state = TaskStateService(sessions=session_turn_store)

    async def _turn_attachment_context(
        self,
        attachment_ids: Sequence[UUID] | None,
        *,
        thread_id: str,
        user_id: str | None,
    ) -> AttachmentTurnContext:
        """Resolve this turn's typed attachment blocks (Level 0, 020).

        Attachments are optional: with no service wired or no ids the turn runs
        exactly as before. When ids are present the blocks are resolved through
        ``AttachmentService``, which re-runs the injection policy and returns
        text already wrapped in the untrusted fence; ``AttachmentError``
        propagates to the API boundary so the caller sees a typed refusal
        instead of a turn that silently drops the user's file.
        """
        if self._attachment_service is None or not attachment_ids:
            if attachment_ids and self._attachment_service is None:
                logger.warning(
                    "attachment.turn_context_skipped",
                    thread_id=thread_id,
                    reason="attachment_service_unavailable",
                    attachment_count=len(attachment_ids),
                )
            return AttachmentTurnContext()
        return await self._attachment_service.build_turn_context(
            attachment_ids=list(attachment_ids),
            user_id=user_id or "",
            thread_id=thread_id,
        )

    async def _turn_untrusted_context(
        self,
        attachment_ids: Sequence[UUID] | None,
        *,
        thread_id: str,
        user_id: str | None,
    ) -> str:
        """Fenced projection of ``_turn_attachment_context`` (prompt slot)."""
        context = await self._turn_attachment_context(
            attachment_ids,
            thread_id=thread_id,
            user_id=user_id,
        )
        return context.fenced_text

    @staticmethod
    def _serialize_pending_attachment_ids(attachment_ids: Sequence[UUID]) -> str:
        return serialize_pending_attachment_ids(list(attachment_ids))

    @staticmethod
    def _parse_pending_attachment_ids(raw: object) -> list[UUID]:
        return parse_pending_attachment_ids(raw)

    async def _pending_attachment_ids(self, *, thread_id: str) -> list[UUID]:
        session = await self._session_service.get_session(thread_id=thread_id)
        return self._pending_ids_from_session(session)

    def _pending_ids_from_session(self, session: SessionRecord | None) -> list[UUID]:
        context = session.context if session is not None else None
        if not isinstance(context, dict):
            return []
        return self._parse_pending_attachment_ids(context.get(PENDING_ATTACHMENT_IDS_KEY))

    async def _resolve_turn_attachment_ids(
        self,
        attachment_ids: Sequence[UUID] | None,
        *,
        thread_id: str,
        text: str = "",
        user_id: str | None = None,
        turn_id: str = "",
        restore_pending: bool = False,
    ) -> list[UUID] | None:
        """Explicit upload ids win; sticky pending is not auto-fenced (SB1).

        Session ``pending_attachment_ids`` stay for mid-graph rehydrate (SB2) when
        Continuity marks a file-bound format/answer. Blind restore poisoned
        follow-ups (joke after webp) by clearing dialog prior (055/Continuity).

        A file picked **by words** («второй», «СФОТ_Банки») is an explicit choice for
        this turn, exactly like an upload or a card click: it fences the file even
        though no new row was uploaded (B2, ``pending_file_choice``).
        """
        session = await self._session_service.get_session(thread_id=thread_id)
        pending = self._pending_ids_from_session(session) if restore_pending else []
        picked = await self._consume_pending_file_choice(
            session=session,
            text=text,
            thread_id=thread_id,
            user_id=user_id,
            turn_id=turn_id,
        )
        explicit = tuple(attachment_ids) if attachment_ids else ()
        if picked is not None:
            explicit = tuple(dict.fromkeys((picked, *explicit)))
        decision = AttachmentStickinessPolicy.decide_entry(
            explicit_ids=explicit or None,
            pending_ids=tuple(pending),
        )
        agent_metrics.record_attachment_sticky(action=decision.reason)
        if decision.clear_pending:
            await self._clear_pending_attachments(thread_id=thread_id)
        if decision.restore_ids:
            return list(decision.restore_ids)
        return None

    async def _clear_pending_attachments(self, *, thread_id: str) -> None:
        await self._session_service.touch_session(
            thread_id=thread_id,
            context_patch={PENDING_ATTACHMENT_IDS_KEY: ""},
        )

    async def _consume_pending_file_choice(
        self,
        *,
        session: SessionRecord | None,
        text: str,
        thread_id: str,
        user_id: str | None,
        turn_id: str,
    ) -> UUID | None:
        """Bind a worded answer to the card the previous turn minted (B2).

        The card's question lives one turn: either these words pick a file, or the
        question expires and the turn runs its ordinary path (no stale card can bind a
        later ask). A machine resume envelope already carries its own pick, so it is
        never re-read here — double-binding would fence two files.

        Returns the picked attachment id, or ``None`` when nothing was picked.
        """
        from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy

        # ``getattr`` because unit tests build a bare instance via ``__new__``: the
        # resolver is optional, and an absent one means the question simply expires.
        resolver = cast("AttachmentReferenceResolver | None", getattr(self, "_file_reference_resolver", None))
        if resolver is None:
            return None
        if ChoiceResumePolicy.try_parse_graph_user_text(text) is not None:
            return None
        state = project_turn_state(
            session,
            thread_id=thread_id,
            policy_version=shipped_policy_version(),
        )
        choice = state.pending_file_choice
        if choice is None:
            return None
        owner = (user_id or "").strip()
        if not owner:
            return None
        resolution = await resolver.resolve_choice_answer(
            user_id=owner,
            thread_id=thread_id,
            choice=choice,
            user_text=text,
            turn_id=turn_id,
        )
        if resolution is None or resolution.attachment_id is None:
            from datetime import UTC, datetime

            from palatium_ai.domain.hitl.file_choice import (
                HITL_FILE_CHOICE_DISMISS_REASON_KEY,
                HITL_FILE_CHOICE_DISMISSED_N_KEY,
                HITL_FILE_CHOICE_HOLD_KEY,
                HITL_FILE_CHOICE_HOLD_SINCE_KEY,
                HITL_FILE_CHOICE_MAP_KEY,
                HITL_FILE_CHOICE_REOFFER_COUNT_KEY,
                HITL_FILE_CHOICE_REOFFER_KEY,
            )
            from palatium_ai.domain.policies.pending_file_choice import PendingFileChoiceExpiryPolicy

            ctx = session.context if session is not None and isinstance(session.context, dict) else {}
            reoffer_count = _parse_session_int(ctx.get(HITL_FILE_CHOICE_REOFFER_COUNT_KEY))
            hold_age = _hold_age_seconds(ctx.get(HITL_FILE_CHOICE_HOLD_SINCE_KEY))
            action = PendingFileChoiceExpiryPolicy.decide(
                text,
                choice,
                reoffer_count=reoffer_count,
                hold_age_seconds=hold_age,
            )
            if action == "reoffer":
                await self._session_service.touch_session(
                    thread_id=thread_id,
                    user_id=user_id,
                    context_patch={
                        HITL_FILE_CHOICE_REOFFER_KEY: "1",
                        HITL_FILE_CHOICE_HOLD_KEY: "",
                        HITL_FILE_CHOICE_HOLD_SINCE_KEY: "",
                        HITL_FILE_CHOICE_DISMISSED_N_KEY: "",
                        HITL_FILE_CHOICE_DISMISS_REASON_KEY: "",
                        HITL_FILE_CHOICE_REOFFER_COUNT_KEY: str(reoffer_count + 1),
                    },
                    status="active",
                )
            elif action == "defer":
                # Phatic («привет»/«спасибо»): keep the open question, no remint, no notice.
                hold_since = str(ctx.get(HITL_FILE_CHOICE_HOLD_SINCE_KEY) or "").strip()
                if not hold_since:
                    hold_since = datetime.now(UTC).isoformat()
                await self._session_service.touch_session(
                    thread_id=thread_id,
                    user_id=user_id,
                    context_patch={
                        HITL_FILE_CHOICE_HOLD_KEY: "1",
                        HITL_FILE_CHOICE_HOLD_SINCE_KEY: hold_since,
                        HITL_FILE_CHOICE_REOFFER_KEY: "",
                        HITL_FILE_CHOICE_DISMISSED_N_KEY: "",
                        HITL_FILE_CHOICE_DISMISS_REASON_KEY: "",
                    },
                    status="active",
                )
            else:
                dismiss_reason = {
                    "exhausted": "reoffer_cap",
                    "defer_expired": "defer_ttl",
                }.get(action, "new_topic")
                await self._session_service.touch_session(
                    thread_id=thread_id,
                    user_id=user_id,
                    context_patch={
                        HITL_FILE_CHOICE_DISMISSED_N_KEY: str(len(choice.names)),
                        HITL_FILE_CHOICE_DISMISS_REASON_KEY: dismiss_reason,
                        HITL_FILE_CHOICE_REOFFER_KEY: "",
                        HITL_FILE_CHOICE_HOLD_KEY: "",
                        HITL_FILE_CHOICE_HOLD_SINCE_KEY: "",
                        HITL_FILE_CHOICE_REOFFER_COUNT_KEY: "",
                        HITL_FILE_CHOICE_MAP_KEY: "",
                    },
                    status="active",
                )
            logger.info(
                "pending_file_choice.expired",
                thread_id=thread_id,
                turn_id=turn_id,
                card_option_count=len(choice.names),
                action=action,
            )
            return None
        from palatium_ai.domain.hitl.file_choice import (
            HITL_FILE_CHOICE_DISMISS_REASON_KEY,
            HITL_FILE_CHOICE_DISMISSED_N_KEY,
            HITL_FILE_CHOICE_HOLD_KEY,
            HITL_FILE_CHOICE_HOLD_SINCE_KEY,
            HITL_FILE_CHOICE_REOFFER_COUNT_KEY,
            HITL_FILE_CHOICE_REOFFER_KEY,
        )

        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            context_patch={
                HITL_FILE_CHOICE_DISMISSED_N_KEY: "",
                HITL_FILE_CHOICE_DISMISS_REASON_KEY: "",
                HITL_FILE_CHOICE_REOFFER_KEY: "",
                HITL_FILE_CHOICE_HOLD_KEY: "",
                HITL_FILE_CHOICE_HOLD_SINCE_KEY: "",
                HITL_FILE_CHOICE_REOFFER_COUNT_KEY: "",
            },
            status="active",
        )
        logger.info(
            "pending_file_choice.consumed",
            thread_id=thread_id,
            turn_id=turn_id,
            reason=resolution.reason,
            card_option_count=len(choice.names),
        )
        return resolution.attachment_id

    def _attachment_context_patch(self, attachment_ids: Sequence[UUID] | None) -> dict[str, object]:
        if not attachment_ids:
            return {}
        return {PENDING_ATTACHMENT_IDS_KEY: self._serialize_pending_attachment_ids(attachment_ids)}

    @staticmethod
    def _user_turn_attachment_payload(
        attachment_ids: Sequence[UUID] | None,
        turn_attachments: AttachmentTurnContext,
    ) -> dict[str, object] | None:
        """Persist UUID refs + display names for UI hydrate after thread switch."""
        if not attachment_ids:
            return None
        names_by_id = {block.attachment_id: block.filename for block in turn_attachments.blocks}
        names = tuple(names_by_id[aid] for aid in attachment_ids if aid in names_by_id)
        return attachment_ids_payload(
            tuple(attachment_ids),
            attachment_names=names or None,
        )

    def _bind_turn_attachment_context(
        self,
        *,
        thread_id: str,
        user_id: str | None,
        primed: AttachmentTurnContext | None = None,
        task_id: str = "",
    ) -> TurnAttachmentContext:
        """Callbacks for continuation_node rehydrate / clear sticky (SB2).

        ``primed`` is what the entry already fenced for this turn. A rehydrate of the
        same ids returns it instead of re-reading the attachment rows and blobs, so one
        turn resolves each attachment exactly once (P5: the duplicated call in logs).
        """

        async def _rehydrate(ids: Sequence[UUID]) -> str:
            wanted = tuple(ids)
            if primed is not None and primed.fenced_text.strip() and primed.attachment_ids == wanted:
                logger.info(
                    "attachment.rehydrate_reused",
                    thread_id=thread_id,
                    attachment_count=len(wanted),
                    reason="same_ids_fenced_at_entry",
                )
                return primed.fenced_text
            # P0-A: cross-thread UUID in dialog prior must not fence foreign text.
            # Entry-path explicit ids still raise AttachmentNotFoundError to the API.
            try:
                return await self._turn_untrusted_context(
                    list(ids),
                    thread_id=thread_id,
                    user_id=user_id,
                )
            except AttachmentNotFoundError:
                logger.warning(
                    "attachment.rehydrate_skipped",
                    thread_id=thread_id,
                    reason="not_in_thread_or_missing",
                    attachment_count=len(ids),
                )
                return ""

        async def _clear() -> None:
            await self._clear_pending_attachments(thread_id=thread_id)

        async def _names_thread_file(text: str) -> bool:
            return await self._graph_runner._names_thread_file(
                text=text,
                thread_id=thread_id,
                user_id=user_id,
                turn_id=task_id,
            )

        return TurnAttachmentContext(
            rehydrate=_rehydrate,
            clear_pending=_clear,
            primed=primed,
            names_thread_file=_names_thread_file,
        )

    @traceable(name="intent_service.classify")
    async def classify(
        self,
        text: str,
        thread_id: str,
        task_id: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        *,
        is_admin: bool = False,
        attachment_ids: Sequence[UUID] | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        attached_skills: Sequence[str] | None = None,
    ) -> IntentTaskResult:
        """Возвращает platform-level классификацию задачи."""
        # A human typed this: neutralize protocol look-alikes before anything stores or
        # prompts with it. Without this, a hand-typed ``<<<HITL_CHOICE_RESUME …>>>`` routed
        # the turn as a card resume and a ``<<<`` anywhere turned the dialog row into a
        # service marker that history sanitation later deleted whole (S1).
        text = _sanitize_turn_text(text, attachment_count=len(attachment_ids or ()))
        resolved_task_id = task_id or str(uuid4())
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=True,
        )
        await self._kill_switch.assert_clear(conversation_id=thread_id)
        await self._cost_budget.assert_daily_allows_turn(
            tenant_key=_tenant_budget_key(user_id=user_id, org_id=org_id, thread_id=thread_id)
        )
        await self._session_service.touch_session(
            thread_id=thread_id,
            user_id=user_id,
            title=_derive_session_title(text),
            context_patch={
                "last_operation": "classify",
                "last_task_id": resolved_task_id,
                "last_user_text": session_user_text_preview(text),
                "org_id": org_id or "",
                "use_memory": use_memory,
            },
        )
        turn_attachments = await self._turn_attachment_context(
            attachment_ids,
            thread_id=thread_id,
            user_id=user_id,
        )
        with turn_file_reference_memo(), turn_attached_skills(attached_skills):
            final_state = await self._graph_runner.run_graph(
                text=text,
                thread_id=thread_id,
                task_id=resolved_task_id,
                user_id=user_id,
                org_id=org_id,
                tenant_key=_tenant_budget_key(user_id=user_id, org_id=org_id, thread_id=thread_id),
                untrusted_context=turn_attachments.fenced_text,
                attachment_context=turn_attachments,
                composer_mode=composer_mode,
                use_memory=use_memory,
            )
        classification = final_state.get("classification")
        critic = final_state.get("critic")
        execution = final_state.get("execution")

        if not isinstance(classification, IntentTaskResult):
            failure_result = IntentTaskResult(
                task_id=resolved_task_id,
                agent_role="intent_classifier",
                status="failure",
                confidence=0.0,
                requires_review=True,
                output=None,
                error="Graph did not produce classification result",
            )
            await self._session_service.touch_session(
                thread_id=thread_id,
                context_patch={
                    "last_operation": "classify",
                    "last_task_id": resolved_task_id,
                    "last_task_kind": "clarification_needed",
                    "candidate_capabilities": [],
                    "requires_mcp": False,
                    "last_status": failure_result.status,
                    "requires_review": failure_result.requires_review,
                    "escalation_reason": "missing_classification_result",
                    "last_error": failure_result.error or "",
                },
                status="needs_review",
            )
            await _write_audit(
                conversation_id=thread_id,
                event="intent_classify_completed",
                metadata={
                    "status": failure_result.status,
                    "task_kind": "clarification_needed",
                    "requires_review": str(failure_result.requires_review),
                },
            )
            return failure_result

        requires_review = classification.requires_review
        status: Literal["success", "failure", "partial"] = classification.status
        escalation_reason = ""
        critic_requires_review = False
        if critic is not None:
            critic_requires_review = bool(getattr(critic, "requires_review", False))
            if critic_requires_review:
                requires_review = True
                escalation_reason = "critic_requires_review"
                if status == "success":
                    status = "partial"
                agent_metrics.record_human_escalation("critic_requires_review")

        routing_intent = final_state.get("routing_intent")
        if routing_intent is not None and classification.output is not None:
            # ContinuityPolicy is the routing source of truth (not raw Intent axes).
            if routing_intent.suppress_intent_hitl and not critic_requires_review:
                requires_review = False
                if status == "partial" and classification.status == "partial":
                    status = "success"
            classification = IntentTaskResult(
                task_id=classification.task_id,
                agent_role=classification.agent_role,
                status=status,
                confidence=classification.confidence,
                requires_review=requires_review,
                output=classification.output.model_copy(
                    update={
                        "task_kind": routing_intent.task_kind,
                        "requires_mcp": routing_intent.requires_mcp,
                        "requires_user_choice": routing_intent.requires_user_choice,
                        "underspecification_kind": routing_intent.underspecification_kind,
                        "candidate_capabilities": routing_intent.candidate_capabilities,
                        "response_shape": routing_intent.response_shape,
                        "reasoning": routing_intent.reasoning,
                    }
                ),
                error=classification.error,
            )
        elif requires_review != classification.requires_review or status != classification.status:
            classification = IntentTaskResult(
                task_id=classification.task_id,
                agent_role=classification.agent_role,
                status=status,
                confidence=classification.confidence,
                requires_review=requires_review,
                output=classification.output,
                error=classification.error,
            )

        if routing_intent is not None:
            resolved_task_kind = routing_intent.task_kind
            candidate_capabilities = list(routing_intent.candidate_capabilities)
            requires_mcp = routing_intent.requires_mcp
        else:
            resolved_task_kind = classification.output.task_kind if classification.output is not None else "clarification_needed"
            candidate_capabilities = (
                list(classification.output.candidate_capabilities) if classification.output is not None else []
            )
            requires_mcp = classification.output.requires_mcp if classification.output is not None else False
        worker = getattr(execution, "agent_role", "none") if execution is not None else "none"
        await self._session_service.touch_session(
            thread_id=thread_id,
            context_patch={
                "last_operation": "classify",
                "last_task_id": resolved_task_id,
                "last_task_kind": resolved_task_kind,
                "candidate_capabilities": candidate_capabilities,
                "requires_mcp": requires_mcp,
                "last_status": classification.status,
                "requires_review": classification.requires_review,
                "worker": worker,
                "escalation_reason": escalation_reason,
            },
            status="needs_review" if classification.requires_review else "active",
        )
        await _write_audit(
            conversation_id=thread_id,
            event="intent_classify_completed",
            metadata={
                "status": classification.status,
                "task_kind": resolved_task_kind,
                "worker": worker,
                "requires_review": str(classification.requires_review),
            },
        )
        return classification

    @traceable(name="intent_service.process")
    async def process(
        self,
        text: str,
        thread_id: str,
        task_id: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        *,
        is_admin: bool = False,
        attachment_ids: Sequence[UUID] | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        attached_skills: Sequence[str] | None = None,
    ) -> FormatterTaskResult:
        """Возвращает финальный отформатированный ответ платформы."""
        turn = await self.finalize_turn(
            text,
            thread_id,
            task_id,
            user_id=user_id,
            org_id=org_id,
            is_admin=is_admin,
            attachment_ids=attachment_ids,
            composer_mode=composer_mode,
            use_memory=use_memory,
            attached_skills=attached_skills,
        )
        return turn.result

    async def finalize_turn(
        self,
        text: str,
        thread_id: str,
        task_id: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        *,
        is_admin: bool = False,
        attachment_ids: Sequence[UUID] | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        user_typed: bool = True,
        attached_skills: Sequence[str] | None = None,
    ) -> FinalizedTurn:
        """Run one turn and hand back the agent result with the diff it produced.

        The JSON endpoint only needs ``result`` (``process``), while a HITL resume must
        also ship ``revision``: both sides of the API then describe the same turn instead
        of one of them re-deriving "is this a revision?".

        ``user_typed`` is fail-closed by default: text from a human is sanitized here.
        The one caller that passes ``False`` is the server-minted HITL envelope, which
        must keep its markers (they were built from the card, not typed).
        """
        if user_typed:
            text = _sanitize_turn_text(text, attachment_count=len(attachment_ids or ()))
        started = perf_counter()
        resolved_task_id = task_id or str(uuid4())
        logger.info(
            "agent.turn.start",
            thread_id=thread_id,
            task_id=resolved_task_id,
            user_id=user_id or "",
            text_chars=len(text),
        )
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=True,
        )
        await self._kill_switch.assert_clear(conversation_id=thread_id)
        tenant_key = _tenant_budget_key(user_id=user_id, org_id=org_id, thread_id=thread_id)
        await self._cost_budget.assert_daily_allows_turn(tenant_key=tenant_key)
        resolved_attachments = await self._resolve_turn_attachment_ids(
            attachment_ids,
            thread_id=thread_id,
            text=text,
            user_id=user_id,
            turn_id=resolved_task_id,
            restore_pending=True,
        )
        # Overlap attachment fence build with session/dialog I/O (Phase 2 latency).
        attachment_task = asyncio.create_task(
            self._turn_attachment_context(
                resolved_attachments,
                thread_id=thread_id,
                user_id=user_id,
            )
        )
        try:
            await self._session_service.touch_session(
                thread_id=thread_id,
                user_id=user_id,
                title=_derive_session_title(text),
                context_patch={
                    "last_operation": "process",
                    "last_task_id": resolved_task_id,
                    "last_user_text": session_user_text_preview(text),
                    "org_id": org_id or "",
                    "use_memory": use_memory,
                    **self._attachment_context_patch(resolved_attachments),
                },
            )
            turn_attachments = await attachment_task
            persist_turn = True
            if self._dialog_turn_store is not None:
                payload = self._user_turn_attachment_payload(resolved_attachments, turn_attachments)
                if task_id is not None:
                    # Caller-supplied id: this may be the one allowed replay of a turn
                    # that died on a SED auth failure (owner step 1.8). The claim runs in
                    # one transaction under the thread lock; a duplicate retry writes
                    # nothing and must not persist its answer either.
                    plan = await self._claim_turn_replay(
                        thread_id=thread_id,
                        task_id=resolved_task_id,
                        content=text,
                        payload=payload,
                    )
                    persist_turn = not plan.is_duplicate
                else:
                    await self._dialog_turn_store.append_turn(
                        thread_id=thread_id,
                        role="user",
                        content=text,
                        task_id=resolved_task_id,
                        payload=payload,
                    )
            untrusted_context = turn_attachments.fenced_text
        except BaseException:
            if not attachment_task.done():
                attachment_task.cancel()
            raise

        cache_ctx = TurnResponseCacheContext(
            cache=self._response_cache,
            tenant_key=tenant_key,
            thread_key=thread_id,
            user_text=text,
        )
        attach_ctx = self._bind_turn_attachment_context(
            thread_id=thread_id,
            user_id=user_id,
            primed=turn_attachments,
            task_id=resolved_task_id,
        )
        with (
            turn_response_cache(cache_ctx),
            turn_attachment_context(attach_ctx),
            turn_attachment_read_memo(),
            turn_file_reference_memo(),
            turn_attached_skills(attached_skills),
        ):
            final_state = await self._graph_runner.run_graph(
                text=text,
                thread_id=thread_id,
                task_id=resolved_task_id,
                user_id=user_id,
                org_id=org_id,
                tenant_key=tenant_key,
                untrusted_context=untrusted_context,
                attachment_context=turn_attachments,
                composer_mode=composer_mode,
                use_memory=use_memory,
            )
        interrupted = _extract_interrupt(final_state)
        revision: DocumentRevision | None = None
        finalized: FinalizedTurn | None = None
        if interrupted is not None:
            with turn_persistence_gate(persist=persist_turn):
                formatted = await self._hitl_flow.finalize_tool_interrupt(
                    interrupt_payload=interrupted,
                    thread_id=thread_id,
                    task_id=resolved_task_id,
                    user_id=user_id,
                    org_id=org_id,
                )
        else:
            # A tool interrupt is not a revised document; otherwise the diff comes from
            # the same single computation that persists the turn.
            with turn_persistence_gate(persist=persist_turn):
                finalized = await self._graph_runner.finalize_formatted_state(
                    final_state,
                    text=text,
                    thread_id=thread_id,
                    task_id=resolved_task_id,
                    user_id=user_id,
                    org_id=org_id,
                    operation="process",
                )
            formatted = finalized.result
            revision = finalized.revision
        await self._after_process_metrics_and_cache(
            final_state=final_state if interrupted is None else None,
            formatted=formatted,
            text=text,
            tenant_key=tenant_key,
            thread_key=thread_id,
            started=started,
            skip_cache=bool(resolved_attachments),
        )
        await self._commit_turn_state(final_state)
        await self._commit_task_state(final_state)
        return FinalizedTurn(
            result=formatted,
            revision=revision,
            # C2b: one resolution of the answer-body form per finished turn. A tool
            # interrupt has no answer body, so it declares nothing.
            response_shape=finalized.response_shape if finalized is not None else None,
            answer_source=finalized.answer_source if finalized is not None else None,
            clarify_answer_source=(finalized.clarify_answer_source if finalized is not None else False),
            attachment_scope=finalized.attachment_scope if finalized is not None else None,
        )

    async def _claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, object] | None,
    ) -> ReplayPlan:
        """Claim a repeated turn id before the retry runs (owner step 1.8).

        The widget heals ``sed_token_missing``/``sed_unauthorized`` by re-exchanging the
        host token and repeating the *same* turn id once. The store performs the whole
        decision in one transaction under the thread lock (``plan_turn_replay``):

        * the failed user/assistant pair is deleted **by row id** and the retry's user
          turn is appended — exactly once;
        * a finished answer with that id is never erased, and a retry that arrives while
          another tab already owns the id writes nothing (``is_duplicate``).

        Duplicate retries still answer their own tab; ``persist_turn=False`` only stops
        the transcript from gaining a second copy. A row without an id, a hole in ``seq``
        or a reused id earlier in the thread is fail-closed: nothing is deleted.
        """
        store = self._dialog_turn_store
        if store is None:
            return ReplayPlan(ReplayDecision.ORDINARY)
        plan = await store.claim_turn_replay(
            thread_id=thread_id,
            task_id=task_id,
            content=content,
            payload=dict(payload) if payload is not None else None,
        )
        log = logger.info if plan.decision is ReplayDecision.REPLAY else logger.warning
        log(
            "turn.replay_claim",
            thread_id=thread_id,
            task_id=task_id,
            decision=plan.decision.value,
            deleted=len(plan.delete_ids),
        )
        return plan

    async def _commit_turn_state(self, final_state: AgentGraphState | None) -> None:
        """Persist this turn's documents once, after the answer exists (SPEC-002 §5).

        A version conflict means a parallel turn in the same thread saved first. The answer
        is already produced, so failing the user's turn over bookkeeping would be worse than
        what the check protects: the row keeps the other turn's state, and the next turn
        re-reads and re-resolves. The conflict is logged, never swallowed silently (050).
        """
        if final_state is None:
            return
        state = final_state.get("turn_state")
        if state is None:
            return
        try:
            await self._turn_state.commit(state)
        except TurnStateVersionConflictError:
            logger.warning(
                "turn_state.commit_conflict",
                thread_id=state.thread_id,
                version=state.version,
            )

    async def _commit_task_state(self, final_state: AgentGraphState | None) -> None:
        """Persist open user_goal / checklist after the answer (P3). Failures are logged only."""
        if final_state is None:
            return
        state = final_state.get("task_state")
        if state is None or not state.is_open:
            return
        try:
            await self._task_state.commit(state)
        except Exception:
            logger.warning("task_state.commit_failed", thread_id=state.thread_id, exc_info=True)

    async def _resolve_response_locale(self, *, thread_id: str, user_text: str) -> str:
        session = await self._session_service.get_session(thread_id=thread_id)
        prior_locale: str | None = None
        ui_locale: str | None = None
        if session is not None and isinstance(session.context, dict):
            prior_raw = session.context.get("response_locale")
            ui_raw = session.context.get("ui_locale")
            prior_locale = prior_raw if isinstance(prior_raw, str) else None
            ui_locale = ui_raw if isinstance(ui_raw, str) else None
        return ReplyLocalePolicy.resolve(
            user_text=user_text,
            prior_locale=prior_locale,
            ui_locale=ui_locale,
        )

    async def _after_process_metrics_and_cache(
        self,
        *,
        final_state: AgentGraphState | None,
        formatted: FormatterTaskResult,
        text: str,
        tenant_key: str,
        thread_key: str,
        started: float,
        skip_cache: bool,
    ) -> None:
        from palatium_ai.application.orchestration import selectors as orch_selectors

        task_kind = "unknown"
        strategy = "unknown"
        locale = "und"
        source_content = ""
        continuation_kind: str | None = None
        trust_prior_for_workers = False
        has_turn_attachments = False
        if final_state is not None:
            routing = final_state.get("routing_intent")
            if routing is not None:
                task_kind = str(getattr(routing, "task_kind", "") or "unknown")
                trust_prior_for_workers = bool(routing.trust_prior_for_workers)
            strategy = str(orch_selectors.selected_strategy(final_state))
            locale = str(final_state.get("response_locale") or "und")
            source_content = orch_selectors.resolved_worker_summary(final_state) or ""
            continuation_kind = orch_selectors.resolved_continuation_kind(final_state)
            has_turn_attachments = bool((final_state.get("untrusted_context") or "").strip())
        elif formatted.output is not None:
            locale = formatted.output.locale or "und"
        agent_metrics.record_turn_duration(
            task_kind=task_kind,
            strategy=strategy,
            duration_seconds=perf_counter() - started,
        )
        if skip_cache or final_state is None:
            return
        await self._response_cache.put_if_cacheable(
            tenant_key=tenant_key,
            thread_key=thread_key,
            user_text=text,
            locale=locale,
            strategy=strategy,
            result=formatted,
            source_content=source_content,
            prior_fingerprint=ResponseCacheKeyPolicy.fingerprint_prior(final_state.get("dialog_window")),
            continuation_kind=continuation_kind,
            trust_prior_for_workers=trust_prior_for_workers,
            has_turn_attachments=has_turn_attachments,
        )

    def _stream_contract(self, user_id: str | None) -> StreamingContract:
        """Streaming contract for this caller — same two-key rollout as the Formatter."""
        mode = resolve_formatter_mode(self._formatter_mode, self._formatter_rollout_pct, user_id)
        if mode == "schema_first":
            return "structured_incremental"
        return "legacy_markdown"

    @traceable(name="intent_service.process_stream")
    async def process_stream(
        self,
        text: str,
        thread_id: str,
        task_id: str | None = None,
        user_id: str | None = None,
        org_id: str | None = None,
        *,
        is_admin: bool = False,
        attachment_ids: Sequence[UUID] | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        attached_skills: Sequence[str] | None = None,
    ) -> AsyncGenerator[dict[str, Any]]:
        """SSE-oriented process: yield hop events, then a final FormatterTaskResult payload."""
        text = _sanitize_turn_text(text, attachment_count=len(attachment_ids or ()))
        started = perf_counter()
        resolved_task_id = task_id or str(uuid4())
        logger.info(
            "agent.turn.start",
            thread_id=thread_id,
            task_id=resolved_task_id,
            user_id=user_id or "",
            text_chars=len(text),
            stream=True,
        )
        await self._session_service.assert_thread_access(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            allow_missing=True,
        )
        await self._kill_switch.assert_clear(conversation_id=thread_id)
        tenant_key = _tenant_budget_key(user_id=user_id, org_id=org_id, thread_id=thread_id)
        await self._cost_budget.assert_daily_allows_turn(tenant_key=tenant_key)
        resolved_attachments = await self._resolve_turn_attachment_ids(
            attachment_ids,
            thread_id=thread_id,
            text=text,
            user_id=user_id,
            turn_id=resolved_task_id,
            restore_pending=True,
        )
        # Overlap attachment fence build with session/dialog I/O (Phase 2 latency).
        attachment_task = asyncio.create_task(
            self._turn_attachment_context(
                resolved_attachments,
                thread_id=thread_id,
                user_id=user_id,
            )
        )
        try:
            await self._session_service.touch_session(
                thread_id=thread_id,
                user_id=user_id,
                title=_derive_session_title(text),
                context_patch={
                    "last_operation": "process_stream",
                    "last_task_id": resolved_task_id,
                    "last_user_text": session_user_text_preview(text),
                    "org_id": org_id or "",
                    "use_memory": use_memory,
                    **self._attachment_context_patch(resolved_attachments),
                },
            )
            turn_attachments = await attachment_task
            persist_turn = True
            if self._dialog_turn_store is not None:
                payload = self._user_turn_attachment_payload(resolved_attachments, turn_attachments)
                if task_id is not None:
                    # Caller-supplied id: the one allowed replay of a turn that died on a
                    # SED auth failure (owner step 1.8). The claim is atomic; a duplicate
                    # retry (another tab) writes nothing, this one or the other.
                    plan = await self._claim_turn_replay(
                        thread_id=thread_id,
                        task_id=resolved_task_id,
                        content=text,
                        payload=payload,
                    )
                    persist_turn = not plan.is_duplicate
                else:
                    await self._dialog_turn_store.append_turn(
                        thread_id=thread_id,
                        role="user",
                        content=text,
                        task_id=resolved_task_id,
                        payload=payload,
                    )
            untrusted = turn_attachments.fenced_text
        except BaseException:
            if not attachment_task.done():
                attachment_task.cancel()
            raise
        final_state: AgentGraphState | None = None
        cache_ctx = TurnResponseCacheContext(
            cache=self._response_cache,
            tenant_key=tenant_key,
            thread_key=thread_id,
            user_text=text,
        )
        attach_ctx = self._bind_turn_attachment_context(
            thread_id=thread_id,
            user_id=user_id,
            primed=turn_attachments,
            task_id=resolved_task_id,
        )
        with (
            turn_response_cache(cache_ctx),
            turn_sse_bridge(TurnSseBridge(stream_contract=self._stream_contract(user_id))),
            turn_attachment_context(attach_ctx),
            turn_attachment_read_memo(),
            turn_file_reference_memo(),
            turn_attached_skills(attached_skills),
        ):
            async for event in self._graph_runner.stream_graph(
                text=text,
                thread_id=thread_id,
                task_id=resolved_task_id,
                user_id=user_id,
                org_id=org_id,
                tenant_key=tenant_key,
                untrusted_context=untrusted,
                attachment_context=turn_attachments,
                composer_mode=composer_mode,
                use_memory=use_memory,
            ):
                if event.get("event") == "final_state":
                    final_state = cast("AgentGraphState", event["state"])
                    continue
                yield event

        if final_state is None:
            yield {
                "event": "error",
                "message": "Graph stream ended without final state",
                "task_id": resolved_task_id,
                "thread_id": thread_id,
            }
            return

        interrupted = _extract_interrupt(final_state)
        revision: DocumentRevision | None = None
        finalized: FinalizedTurn | None = None
        if interrupted is not None:
            with turn_persistence_gate(persist=persist_turn):
                formatted = await self._hitl_flow.finalize_tool_interrupt(
                    interrupt_payload=interrupted,
                    thread_id=thread_id,
                    task_id=resolved_task_id,
                    user_id=user_id,
                    org_id=org_id,
                )
        else:
            # W7b: the same diff that lands in the persisted turn, so a live revision is
            # visible without a reload. A tool interrupt is not a revised document.
            with turn_persistence_gate(persist=persist_turn):
                finalized = await self._graph_runner.finalize_formatted_state(
                    final_state,
                    text=text,
                    thread_id=thread_id,
                    task_id=resolved_task_id,
                    user_id=user_id,
                    org_id=org_id,
                    operation="process_stream",
                )
            formatted = finalized.result
            revision = finalized.revision
        await self._after_process_metrics_and_cache(
            final_state=final_state if interrupted is None else None,
            formatted=formatted,
            text=text,
            tenant_key=tenant_key,
            thread_key=thread_id,
            started=started,
            skip_cache=bool(resolved_attachments),
        )
        await self._commit_turn_state(final_state)
        await self._commit_task_state(final_state)
        frame = stream_result_frame(
            formatted,
            task_id=resolved_task_id,
            thread_id=thread_id,
            revision=revision,
            response_shape=finalized.response_shape if finalized is not None else None,
            answer_source=finalized.answer_source if finalized is not None else None,
            clarify_answer_source=(finalized.clarify_answer_source if finalized is not None else False),
            attachment_scope=finalized.attachment_scope if finalized is not None else None,
        )
        auth_frame = _sed_auth_required_frame(
            final_state if interrupted is None else None,
            task_id=resolved_task_id,
            thread_id=thread_id,
        )
        if auth_frame is not None:
            yield auth_frame
        yield frame

    @traceable(name="intent_service.process_hitl_choice")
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
        return await self._hitl_flow.process_hitl_choice(
            thread_id=thread_id,
            action_id=action_id,
            card=card,
            user_id=user_id,
            org_id=org_id,
            is_admin=is_admin,
            action_ids=action_ids,
        )

    @traceable(name="intent_service.acknowledge_quality_approve")
    async def acknowledge_quality_approve(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        is_admin: bool = False,
        content_sha256: str | None = None,
    ) -> None:
        """Approve quality HITL: keep answer, clear revision counters, record content digest."""
        return await self._hitl_flow.acknowledge_quality_approve(
            thread_id=thread_id,
            user_id=user_id,
            is_admin=is_admin,
            content_sha256=content_sha256,
        )

    @traceable(name="intent_service.revise_after_quality_reject")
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
        return await self._hitl_flow.revise_after_quality_reject(
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            is_admin=is_admin,
            feedback=feedback,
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
        """Resume a graph paused on mcp_tool_approval after HITL resolve."""
        return await self._hitl_flow.resume_after_tool_approval(
            thread_id=thread_id,
            task_id=task_id,
            action_id=action_id,
            card_id=card_id,
            user_id=user_id,
            org_id=org_id,
            is_admin=is_admin,
        )

    async def deny_tool_interrupt(
        self,
        *,
        thread_id: str,
        task_id: str,
        card_id: str,
        reason: str,
    ) -> None:
        """HitlDenyResumePort: clear open tool-approval interrupt with reject."""
        await self._hitl_flow.system_deny_tool_interrupt(
            thread_id=thread_id,
            task_id=task_id,
            card_id=card_id,
            reason=reason,
        )


def _parse_session_int(raw: object) -> int:
    """Decimal session counter → non-negative int (bad values → 0)."""
    try:
        return max(0, int(str(raw or "").strip() or "0"))
    except ValueError:
        return 0


def _hold_age_seconds(raw_since: object) -> float | None:
    """Seconds since ISO hold timestamp; ``None`` when absent or unparseable."""
    from datetime import UTC, datetime

    text = str(raw_since or "").strip()
    if not text:
        return None
    try:
        stamped = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=UTC)
    return max(0.0, (datetime.now(UTC) - stamped).total_seconds())
