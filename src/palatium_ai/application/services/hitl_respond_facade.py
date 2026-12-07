# src/palatium_ai/application/services/hitl_respond_facade.py

"""HITL resolve + graph resume orchestration (moved out of presentation routers)."""

from __future__ import annotations

from typing import TYPE_CHECKING, assert_never

from pydantic import BaseModel

from palatium_ai.application.services.hitl_service import (
    HitlCardConflictError,
    HitlCardGoneError,
    HitlCardNotFoundError,
    HitlInvalidActionError,
)
from palatium_ai.application.services.intent_turn_helpers import FinalizedTurn
from palatium_ai.application.services.kill_switch import KillSwitchEngagedError
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import (
    CodeBlock,
    ContentDocument,
    DocumentMeta,
    DocumentRevision,
    ParagraphBlock,
)
from palatium_ai.domain.hitl.cards import HITLCardView, HITLResolveRequest, HITLResolveResult
from palatium_ai.domain.sessions.errors import SessionOwnershipError

if TYPE_CHECKING:
    from palatium_ai.application.services.attachment_service import AttachmentService
    from palatium_ai.application.services.code_execute_service import CodeExecuteService
    from palatium_ai.application.services.document_ingest_service import DocumentIngestService
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.application.services.intent_service import IntentService
    from palatium_ai.application.services.memory_clear_service import MemoryClearService
    from palatium_ai.application.services.memory_consolidate_service import MemoryConsolidateService
    from palatium_ai.application.services.memory_forget_service import MemoryForgetService
    from palatium_ai.application.services.memory_save_service import MemorySaveService
    from palatium_ai.application.services.memory_verify_service import MemoryVerifyService
    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.application.services.skill_manage_service import SkillManageService

_OFF_GRAPH_TOOL_PREFIXES: tuple[str, ...] = (
    "doc-ingest-",
    "mem-save-",
    "mem-forget-",
    "mem-clear-",
    "mem-verify-",
    "skill-manage-",
    "mem-extract-",
    "att-index-",
    "att-restore-",
    "att-analyze-",
    "code-exec-",
)


def _is_off_graph_tool_task(task_id: str) -> bool:
    return any(task_id.startswith(prefix) for prefix in _OFF_GRAPH_TOOL_PREFIXES)


_OFF_GRAPH_DEFAULT_SUMMARY: tuple[tuple[str, str], ...] = (
    ("att-analyze-", "off_graph_attachment_analysis_empty"),
    ("att-index-", "off_graph_attachment_indexed"),
    ("att-restore-", "off_graph_attachment_restored"),
    ("mem-save-", "off_graph_memory_saved"),
    ("mem-forget-", "off_graph_memory_forgotten"),
    ("mem-clear-", "off_graph_memory_cleared"),
    ("mem-verify-", "off_graph_memory_verified"),
    ("skill-manage-", "off_graph_skill_managed"),
    ("mem-extract-", "off_graph_memory_extraction_queued"),
    ("code-exec-", "off_graph_code_executed"),
)


def _off_graph_summary_code(task_id: str) -> str | None:
    for prefix, code in _OFF_GRAPH_DEFAULT_SUMMARY:
        if task_id.startswith(prefix):
            return code
    return None


def _render_summary_code(
    code: str,
    *,
    locale: str,
    params: dict[str, object] | None = None,
    prose_hint: str = "",
) -> str:
    """Localize a summary code, formatting it with data the payload already carries.

    ``prose_hint`` is the card's own text: when the sticky locale is ``und`` (no session
    record) the script of the question the user just answered is still a real signal, and it
    is the same rule ``HitlCopyPolicy`` applies to card chrome — never a hardcoded language.

    A placeholder the payload does not supply returns ``""``: the caller then falls back to
    the code for the task prefix. Substituting a guessed value would be worse than a shorter,
    truthful sentence — the same fail-closed rule the copy registry follows everywhere.
    """
    from palatium_ai.application.agents.formatter.messages import localized_message

    template = localized_message(locale, code, user_text=prose_hint)
    if not template:
        return ""
    if "{" not in template:
        return template
    if not params:
        # A template with a slot and no data for it: printing ``{skill}`` is worse than the
        # shorter prefix default, and guessing a value is worse than both.
        return ""
    try:
        return template.format_map(params)
    except KeyError, IndexError, ValueError:
        return ""


def _formatter_from_off_graph_payload(
    *,
    task_id: str,
    payload: dict[str, object] | None,
    locale: str = "und",
    prose_hint: str = "",
) -> FormatterTaskResult | None:
    """Map off-graph mutation payload into a chat document (analyze summary, etc.).

    Three sources, in strict order, because a side effect that already happened owes an
    answer and the *kind* of text decides who may write it:

    1. ``summary`` — data the service measured (an analysis, a document excerpt). Rendered
       verbatim; replacing measured content with chrome would hide the result.
    2. ``summary_code`` (+ optional ``summary_params``) — chrome for a closed outcome. The
       service names the fact, the registry owns the sentence, so a Russian turn gets Russian.
    3. the task-prefix default — the card was approved but the service said nothing.

    ``code-exec-*`` builds status + stdout/stderr ``CodeBlock``s; the UNTRUSTED fence stays
    in ``fenced_output`` for tool/LLM paths and never enters chat blocks (ADR 0029 / Kimi UX).
    """
    if not payload:
        return None
    if task_id.startswith("code-exec-"):
        return _formatter_from_code_execute_payload(
            task_id=task_id,
            payload=payload,
            locale=locale,
            prose_hint=prose_hint,
        )
    summary = str(payload.get("summary", "")).strip()
    if not summary:
        code = str(payload.get("summary_code", "")).strip()
        params = payload.get("summary_params")
        if code:
            summary = _render_summary_code(
                code,
                locale=locale,
                params=params if isinstance(params, dict) else None,
                prose_hint=prose_hint,
            )
    if not summary:
        default_code = _off_graph_summary_code(task_id)
        summary = _render_summary_code(default_code, locale=locale, prose_hint=prose_hint) if default_code else ""
    if not summary:
        return None

    from palatium_ai.domain.policies.locale import ReplyLocalePolicy

    doc_locale = ReplyLocalePolicy.normalize(locale) or ReplyLocalePolicy.resolve(user_text=summary)
    doc = ContentDocument(
        locale=doc_locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=summary[:8000]),),
        meta=DocumentMeta(confidence=1.0, requires_review=False, source_refs=(), interaction="none"),
    )
    return FormatterTaskResult(
        task_id=task_id,
        agent_role="formatter",
        status="success",
        confidence=1.0,
        requires_review=False,
        error=None,
        output=doc,
        hitl_cards=(),
    )


def _formatter_from_code_execute_payload(
    *,
    task_id: str,
    payload: dict[str, object],
    locale: str,
    prose_hint: str,
) -> FormatterTaskResult | None:
    """User-facing Python Run document: status line + optional stdout/stderr code fences."""
    from palatium_ai.domain.policies.locale import ReplyLocalePolicy

    ran = any(key in payload for key in ("outcome", "stdout", "stderr", "fenced_output", "summary_code"))
    outcome = str(payload.get("outcome") or "").strip() or "error"
    exit_raw = payload.get("exit_code")
    detail = f" (exit {exit_raw})" if isinstance(exit_raw, int) else ""
    if ran:
        raw_params = payload.get("summary_params")
        params: dict[str, object]
        if isinstance(raw_params, dict):
            params = {str(key): value for key, value in raw_params.items()}
        else:
            params = {"outcome": outcome, "detail": detail}
        status = _render_summary_code(
            str(payload.get("summary_code") or "off_graph_code_execute_result").strip() or "off_graph_code_execute_result",
            locale=locale,
            params=params,
            prose_hint=prose_hint,
        )
    else:
        status = ""
    if not status:
        status = _render_summary_code(
            "off_graph_code_executed",
            locale=locale,
            prose_hint=prose_hint,
        )
    if not status:
        status = f"Python Run: {outcome}{detail}"

    # Legacy payloads may still carry a fenced summary — never paint markers in chat.
    if "UNTRUSTED_TOOL_OUTPUT" in status:
        status = (
            _render_summary_code(
                "off_graph_code_executed",
                locale=locale,
                prose_hint=prose_hint,
            )
            or f"Python Run: {outcome}{detail}"
        )

    blocks: list[ParagraphBlock | CodeBlock] = [
        ParagraphBlock(type="paragraph", text=status[:8000]),
    ]
    stdout = str(payload.get("stdout") or "").strip()
    if stdout:
        blocks.append(CodeBlock(type="code", language="text", filename="stdout", content=stdout[:50_000]))
    stderr = str(payload.get("stderr") or "").strip()
    if stderr:
        blocks.append(CodeBlock(type="code", language="text", filename="stderr", content=stderr[:50_000]))
    denied = str(payload.get("denied_reason") or "").strip()
    if denied and not stdout and not stderr:
        blocks.append(ParagraphBlock(type="paragraph", text=denied[:8000]))

    doc_locale = ReplyLocalePolicy.normalize(locale) or ReplyLocalePolicy.resolve(user_text=status)
    doc = ContentDocument(
        locale=doc_locale,
        title=None,
        blocks=tuple(blocks),
        meta=DocumentMeta(confidence=1.0, requires_review=False, source_refs=(), interaction="none"),
    )
    return FormatterTaskResult(
        task_id=task_id,
        agent_role="formatter",
        status="success",
        confidence=1.0,
        requires_review=False,
        error=None,
        output=doc,
        hitl_cards=(),
    )


def code_execute_result_document(
    *,
    task_id: str,
    payload: dict[str, object],
    locale: str,
    prose_hint: str = "",
) -> FormatterTaskResult | None:
    """Public entry for the Run-click path (ADR 0045): one renderer, both approvers.

    The card approve and the Run click must produce the same answer body, so this
    delegates to the mapping the resume path already uses instead of a second copy.
    """
    return _formatter_from_code_execute_payload(
        task_id=task_id,
        payload=payload,
        locale=locale,
        prose_hint=prose_hint,
    )


class HitlPendingMutationUnavailableError(RuntimeError):
    """An approved off-graph mutation has no configured service to execute it.

    Raised *before* ``resolve``, so the card stays pending: resolving consumes the one-time
    nonce and flips the status, and a card that reads "approved" while nothing was written is
    a silent failure. The operator sees a 503 with this message and the user can retry the
    same button once the service is wired.
    """

    def __init__(self, task_id: str) -> None:
        super().__init__(
            f"pending mutation for task {task_id!r} has no configured service; "
            "the approval was not applied and the card is still pending"
        )
        self.task_id = task_id


class HitlRespondOutcome(BaseModel):
    """Resolve result plus optional resumed formatter output and its diff.

    ``revision`` rides beside ``resumed`` for the same reason it rides beside the SSE
    ``result`` frame: the diff is a turn fact, not part of the agent contract (030). A
    client that swaps the document on resume can therefore paint the marks immediately
    instead of waiting for a hydrate.

    ``response_shape`` rides here for the same reason (C2b): the resumed answer is a new
    answer body, and the artifact affordance must judge it by the form the server declared
    rather than by block mass alone.

    Continuity ``answer_source`` axes ride for composer chrome (ADR 0032) — same live
    and hydrated parity as the SSE ``result`` frame.
    """

    model_config = {"frozen": True}

    resolve: HITLResolveResult
    resumed: FormatterTaskResult | None = None
    revision: DocumentRevision | None = None
    response_shape: str | None = None
    answer_source: str | None = None
    clarify_answer_source: bool = False
    attachment_scope: str | None = None


class HitlRespondFacade:
    """Resolve HITL cards and resume LangGraph when appropriate."""

    def __init__(
        self,
        *,
        hitl_service: HitlService,
        intent_service: IntentService,
        document_ingest_service: DocumentIngestService | None = None,
        memory_save_service: MemorySaveService | None = None,
        memory_forget_service: MemoryForgetService | None = None,
        memory_clear_service: MemoryClearService | None = None,
        memory_verify_service: MemoryVerifyService | None = None,
        skill_manage_service: SkillManageService | None = None,
        memory_consolidate_service: MemoryConsolidateService | None = None,
        attachment_index_service: AttachmentService | None = None,
        code_execute_service: CodeExecuteService | None = None,
        session_service: SessionService | None = None,
    ) -> None:
        self._hitl = hitl_service
        self._intent = intent_service
        self._document_ingest = document_ingest_service
        self._memory_save = memory_save_service
        self._memory_forget = memory_forget_service
        self._memory_clear = memory_clear_service
        self._memory_verify = memory_verify_service
        self._skill_manage = skill_manage_service
        self._memory_consolidate = memory_consolidate_service
        self._attachment_index = attachment_index_service
        self._code_execute = code_execute_service
        self._session_service = session_service

    async def respond(
        self,
        card_id: str,
        body: HITLResolveRequest,
        *,
        actor_subject: str,
        actor_org_id: str | None,
        is_admin: bool,
        escalated: bool = False,
        acting_manager: bool = False,
    ) -> HitlRespondOutcome:
        """Resolve card and optionally resume the graph."""
        # Fail closed *before* resolve: resolving consumes the nonce and closes the card, so a
        # missing mutation service after that point is indistinguishable from success.
        await self._assert_pending_mutation_available(card_id=card_id, body=body)
        if escalated:
            resolve = await self._hitl.resolve_escalated(card_id, body, actor_subject=actor_subject)
        else:
            resolve = await self._hitl.resolve(card_id, body, actor_subject=actor_subject)

        card = await self._hitl.get_card(card_id)
        if card is None:
            raise HitlCardNotFoundError(f"HITL card not found: {card_id}")

        resumed = await self._resume_after_resolve(
            card=card,
            body=body,
            resolve=resolve,
            actor_subject=actor_subject,
            actor_org_id=actor_org_id,
            is_admin=is_admin,
            acting_manager=acting_manager,
        )
        if resumed is None:
            return HitlRespondOutcome(resolve=resolve)
        return HitlRespondOutcome(
            resolve=resolve,
            resumed=resumed.result,
            revision=resumed.revision,
            response_shape=resumed.response_shape,
            answer_source=resumed.answer_source,
            clarify_answer_source=resumed.clarify_answer_source,
            attachment_scope=resumed.attachment_scope,
        )

    async def _assert_pending_mutation_available(
        self,
        *,
        card_id: str,
        body: HITLResolveRequest,
    ) -> None:
        """Refuse an approve whose off-graph mutation has no service wired.

        Called before ``resolve`` on purpose: that call consumes the one-time nonce and
        marks the card resolved, so checking afterwards would produce a card that reads
        "approved" while no side effect ran (the silent success this guards against).
        Only approve is gated — reject writes nothing, and its missing ``discard_pending``
        merely leaves a payload to expire on its TTL.
        """
        if body.action_id != "approve":
            return
        card = await self._hitl.get_card(card_id)
        if card is None or card.purpose != "mcp_tool_approval":
            return  # resolve() raises its own not-found / purpose contract
        if card.status not in {"pending", "escalated"}:
            return  # replay or conflict: resolve() already has the final answer
        if not _is_off_graph_tool_task(card.task_id):
            return  # graph resume path owns its failure handling
        service = self._pending_mutation_service(card.task_id)
        if service is None or getattr(service, "execute_after_approval", None) is None:
            agent_metrics.record_hitl_deny("pending_mutation_unavailable")
            raise HitlPendingMutationUnavailableError(card.task_id)

    async def _resume_after_resolve(
        self,
        *,
        card: HITLCardView,
        body: HITLResolveRequest,
        resolve: HITLResolveResult,
        actor_subject: str,
        actor_org_id: str | None,
        is_admin: bool,
        acting_manager: bool,
    ) -> FinalizedTurn | None:
        if resolve.replayed:
            return None
        resume_user_id, resume_org_id = self._resume_identity(
            card,
            acting_manager=acting_manager,
            actor_subject=actor_subject,
            actor_org_id=actor_org_id,
        )
        try:
            return await self._perform_resume(
                card,
                body,
                resume_user_id=resume_user_id,
                resume_org_id=resume_org_id,
                is_admin=is_admin,
            )
        except Exception as exc:
            if card.purpose == "mcp_tool_approval" and not _is_off_graph_tool_task(card.task_id):
                await self._compensate_tool_resume_failure(card=card, cause=exc)
            raise

    def _resume_identity(
        self,
        card: HITLCardView,
        *,
        acting_manager: bool,
        actor_subject: str,
        actor_org_id: str | None,
    ) -> tuple[str, str]:
        if acting_manager:
            owner = (card.owner_user_id or "").strip()
            if not owner:
                msg = "Escalated card missing owner_user_id; cannot resume thread"
                raise ValueError(msg)
            return owner, (card.org_id or "").strip() or (actor_org_id or "")
        return actor_subject.strip(), (actor_org_id or "").strip() or (card.org_id or "").strip()

    @staticmethod
    async def _resolve_pending_mutation(
        service: object | None,
        *,
        action_id: str,
        task_id: str,
    ) -> dict[str, object] | None:
        """Approve/reject a pending mutation service when configured.

        Returns the approve-path payload (if any) so callers can surface it in UI.
        """
        if service is None:
            return None
        if action_id == "approve":
            execute = getattr(service, "execute_after_approval", None)
            if execute is not None:
                result = await execute(task_id=task_id)
                return result if isinstance(result, dict) else None
            return None
        if action_id == "reject":
            discard = getattr(service, "discard_pending", None)
            if discard is not None:
                await discard(task_id=task_id)
        return None

    def _pending_mutation_service(self, task_id: str) -> object | None:
        """Resolve pending mutation service for an off-graph tool task id."""
        if task_id.startswith("doc-ingest-"):
            return self._document_ingest
        if task_id.startswith("mem-save-"):
            return self._memory_save
        if task_id.startswith("mem-forget-"):
            return self._memory_forget
        if task_id.startswith("mem-clear-"):
            return self._memory_clear
        if task_id.startswith("mem-verify-"):
            return self._memory_verify
        if task_id.startswith("skill-manage-"):
            return self._skill_manage
        if task_id.startswith("mem-extract-"):
            return self._memory_consolidate
        if task_id.startswith(("att-index-", "att-restore-", "att-analyze-")):
            return self._attachment_index
        if task_id.startswith("code-exec-"):
            return self._code_execute
        return None

    async def _perform_resume(
        self,
        card: HITLCardView,
        body: HITLResolveRequest,
        *,
        resume_user_id: str,
        resume_org_id: str,
        is_admin: bool,
    ) -> FinalizedTurn | None:
        if card.purpose == "mcp_tool_approval":
            if _is_off_graph_tool_task(card.task_id):
                payload = await self._resolve_pending_mutation(
                    self._pending_mutation_service(card.task_id),
                    action_id=body.action_id,
                    task_id=card.task_id,
                )
                if body.action_id == "approve":
                    # Off-graph mutation summary is a new one-block answer, never a diff.
                    from palatium_ai.application.services.session_locale import (
                        resolve_thread_response_locale,
                    )

                    locale = await resolve_thread_response_locale(
                        self._session_service,
                        thread_id=card.thread_id,
                        fallback_text=str((payload or {}).get("summary", "")) or card.title,
                    )
                    formatted = _formatter_from_off_graph_payload(
                        task_id=card.task_id,
                        payload=payload,
                        locale=locale,
                        prose_hint=card.title,
                    )
                    return FinalizedTurn(result=formatted) if formatted is not None else None
                return None
            return await self._intent.resume_after_tool_approval(
                thread_id=card.thread_id,
                task_id=card.task_id,
                action_id=body.action_id,
                card_id=card.card_id,
                user_id=resume_user_id,
                org_id=resume_org_id,
                is_admin=is_admin,
            )
        if card.purpose == "user_choice":
            return await self._intent.process_hitl_choice(
                thread_id=card.thread_id,
                action_id=body.action_id,
                card=card,
                user_id=resume_user_id,
                org_id=resume_org_id,
                is_admin=is_admin,
                action_ids=body.action_ids or None,
            )
        if card.purpose == "quality_review":
            return await self._resume_quality_review(
                card,
                body,
                resume_user_id=resume_user_id,
                resume_org_id=resume_org_id,
                is_admin=is_admin,
            )
        # HITLCardPurpose is a closed Literal: assert_never() is the runtime
        # fail-closed guard (035) *and* the compile-time exhaustiveness check — a new
        # purpose without a handler fails the build instead of returning None.
        assert_never(card.purpose)

    async def _resume_quality_review(
        self,
        card: HITLCardView,
        body: HITLResolveRequest,
        *,
        resume_user_id: str,
        resume_org_id: str,
        is_admin: bool,
    ) -> FinalizedTurn | None:
        if body.action_id == "reject":
            return await self._intent.revise_after_quality_reject(
                thread_id=card.thread_id,
                task_id=card.task_id,
                user_id=resume_user_id,
                org_id=resume_org_id,
                is_admin=is_admin,
                feedback=body.feedback,
            )
        if body.action_id == "approve":
            await self._intent.acknowledge_quality_approve(
                thread_id=card.thread_id,
                user_id=resume_user_id,
                is_admin=is_admin,
                content_sha256=card.content_sha256,
            )
        return None

    async def _compensate_tool_resume_failure(
        self,
        *,
        card: HITLCardView,
        cause: BaseException,
    ) -> None:
        try:
            await self._intent.deny_tool_interrupt(
                thread_id=card.thread_id,
                task_id=card.task_id,
                card_id=card.card_id,
                reason=f"resume_failed:{type(cause).__name__}",
            )
            agent_metrics.record_hitl_deny("resume_compensated_deny")
        except Exception:  # noqa: BLE001  # best-effort compensation; the deny is recorded anyway (020)
            agent_metrics.record_hitl_deny("resume_compensate_failed")


__all__ = [
    "HitlCardConflictError",
    "HitlCardGoneError",
    "HitlCardNotFoundError",
    "HitlInvalidActionError",
    "HitlPendingMutationUnavailableError",
    "HitlRespondFacade",
    "HitlRespondOutcome",
    "KillSwitchEngagedError",
    "SessionOwnershipError",
]
