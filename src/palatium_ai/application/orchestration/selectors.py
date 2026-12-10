# src/palatium_ai/application/orchestration/selectors.py

"""Typed helpers для чтения данных из AgentGraphState."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from palatium_ai.application.orchestration.policy import TurnPolicy
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.context_packet_factory import ContextPacketFactory
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import WorkerResult
from palatium_ai.domain.agents.execution import ExecutionStrategy
from palatium_ai.domain.agents.intent import IntentTaskResult, TaskKind
from palatium_ai.domain.agents.supervisor import SupervisorTaskResult, WorkerRoute
from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.contextualizer import ContinuationKind
from palatium_ai.domain.memory.recall import MemoryHint
from palatium_ai.domain.memory.tool_output import compress_worker_context
from palatium_ai.domain.policies import (
    RESPONSE_SHAPE_DEFAULT,
    ContinuityPolicy,
    EffectiveRoutingIntent,
    GroundingMode,
    ResponseShape,
    budget_untrusted_text,
)
from palatium_ai.domain.policies.attachment_focus import AttachmentPromptPolicy
from palatium_ai.domain.policies.types import (
    ATTACHMENT_FOCUS_DEFAULT,
    TASK_CLASS_DEFAULT,
    TASK_CLASSES,
    AttachmentFocus,
    ResolvedUncertaintyDisposition,
    TaskClass,
    TransformationKind,
)
from palatium_ai.domain.turn.state import AddressFormality

_CONTEXT_PACKET_FACTORY = ContextPacketFactory()
logger = get_logger(__name__)

#: Источник подсказки, который живёт столько же, сколько тред: пин пользователя.
_SCRATCHPAD_SOURCE = "scratchpad"


@dataclass(frozen=True, slots=True)
class MemoryChannels:
    """Два канала подсказок для форматера (D4b-2): долгосрочное и заметки треда."""

    hints: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def _prompt_budget(state: AgentGraphState) -> MemoryPromptBudget:
    budget = state.get("prompt_budget")
    if isinstance(budget, MemoryPromptBudget):
        return budget
    return MemoryPromptBudget()


def prompt_budget(state: AgentGraphState) -> MemoryPromptBudget:
    """Return graph prompt budget (public accessor for node_inputs)."""
    return _prompt_budget(state)


def _clip_worker_text(state: AgentGraphState, text: str | None) -> str | None:
    if text is None or not text.strip():
        return text
    budget = _prompt_budget(state)
    return compress_worker_context(
        text,
        max_chars=budget.worker_summary_max_chars,
        label="worker",
    )


def require_task_id(state: AgentGraphState) -> str:
    """Fail-closed read of invoke-time ``task_id`` (always set by IntentGraphRunner)."""
    task_id = state.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("AgentGraphState.task_id is required")
    return task_id


def resolved_user_text(state: AgentGraphState) -> str:
    """Rewritten query if Contextualizer ran, else raw user_text."""
    effective = state.get("effective_user_text")
    if isinstance(effective, str) and effective.strip():
        return effective
    raw = state.get("user_text")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("AgentGraphState.user_text is required")
    return raw


def resolved_profile_slot_answer(state: AgentGraphState) -> dict[str, str]:
    """Slot value this turn carried when it answered the assistant's own slot question.

    Empty when the turn is not an answer to a slot question. Read by the Formatter to
    confirm the stored fact instead of greeting or asking again (owner hypothesis, X1).

    ``reason`` is preserved when present (P3b: address preference → «Хорошо, {name}»).
    """
    raw = state.get("profile_slot_answer")
    if not isinstance(raw, dict):
        return {}
    slot = raw.get("slot")
    value = raw.get("value")
    if not isinstance(slot, str) or not slot.strip():
        return {}
    if not isinstance(value, str) or not value.strip():
        return {}
    out: dict[str, str] = {"slot": slot.strip(), "value": value.strip()}
    reason = raw.get("reason")
    if isinstance(reason, str) and reason.strip():
        out["reason"] = reason.strip()
    return out


def resolved_profile_name_hypothesis(state: AgentGraphState) -> dict[str, str]:
    """Bare-name staging for this turn: ask «Тебя зовут X?», do not assert verified yet."""
    raw = state.get("profile_name_hypothesis")
    if not isinstance(raw, dict):
        return {}
    slot = raw.get("slot")
    value = raw.get("value")
    if not isinstance(slot, str) or not slot.strip():
        return {}
    if not isinstance(value, str) or not value.strip():
        return {}
    return {"slot": slot.strip(), "value": value.strip()}


def _recall_records(state: AgentGraphState) -> tuple[MemoryHint, ...]:
    """Подсказки recall после фильтра коррекции — единственный проход.

    Один проход нужен, чтобы ``memory_hints``, ``memory_hint_kinds`` и канал заметок
    (D4b-2) не разошлись на обрезанной строке: бюджет тратится здесь и только здесь.
    W10 2b: отменённые диалогом утверждения сюда не попадают.
    """
    from palatium_ai.domain.memory.recall import MemoryRecallBundle

    recall = state.get("memory_recall")
    if not isinstance(recall, MemoryRecallBundle):
        return ()
    records = recall.hint_records()
    window = state.get("dialog_window")
    turns = getattr(window, "turns", None) if window is not None else None
    if not turns:
        return records
    from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy

    kept = set(DialogCorrectionPolicy.filter_superseded_texts(tuple(record.text for record in records), turns))
    return tuple(record for record in records if record.text.strip() in kept)


def memory_hints(state: AgentGraphState) -> tuple[str, ...]:
    """Тексты подсказок recall — все источники (Formatter / Researcher / ContextWeaver).

    Возвращает пустой tuple, если recall отсутствует или не содержит подсказок.
    """
    return tuple(record.text for record in _recall_records(state))


def worker_memory_hints(state: AgentGraphState) -> tuple[str, ...]:
    """Hints for Researcher / prior-bound workers after Continuity pin hygiene.

    On ``new_topic``, scratchpad *asks* (kind≠preference) must not ride into the
    worker payload next to «do not reference the previous discussion» (sprint B).
    Preference pins still personalise. Other continuation kinds keep the full set.
    """
    records = _recall_records(state)
    intent = routing_intent(state)
    if intent is not None and intent.continuation_kind == "new_topic":
        records = tuple(
            record for record in records if record.source != _SCRATCHPAD_SOURCE or record.kind.strip().lower() == "preference"
        )
    return tuple(record.text for record in records)


def memory_hint_kinds(state: AgentGraphState) -> tuple[str, ...]:
    """MemoryType per hint, aligned with ``memory_hints`` (060).

    Consumers that personalise (Formatter) must tell a preference from a pinned ask;
    empty means "kind unknown", which keeps the legacy first-N slice.
    """
    return tuple(record.kind for record in _recall_records(state))


def formatter_memory_channels(state: AgentGraphState) -> MemoryChannels:
    """Два канала форматера из одного прохода recall (D4b-2).

    Пин scratchpad — просьба пользователя в этом треде, а не факт о нём: он уходит
    в ``notes`` и рисуется блоком ``RECENT NOTES``. Остальное — ``hints``/``kinds``
    для ``### Memory hints``. Пересечения быть не может: каналы — дополнения.
    On ``new_topic``, non-preference scratchpad asks stay out of notes (sprint B).
    """
    records = _recall_records(state)
    durable = tuple(record for record in records if record.source != _SCRATCHPAD_SOURCE)
    intent = routing_intent(state)
    if intent is not None and intent.continuation_kind == "new_topic":
        notes = tuple(
            record.text
            for record in records
            if record.source == _SCRATCHPAD_SOURCE and record.kind.strip().lower() == "preference"
        )
    else:
        notes = tuple(record.text for record in records if record.source == _SCRATCHPAD_SOURCE)
    return MemoryChannels(
        hints=tuple(record.text for record in durable),
        kinds=tuple(record.kind for record in durable),
        notes=notes,
    )


def resolved_response_locale(state: AgentGraphState) -> str:
    """BCP-47 pin from graph state (ReplyLocalePolicy); fallback resolve from user_text."""
    from palatium_ai.domain.policies.locale import ReplyLocalePolicy

    pinned = state.get("response_locale")
    if isinstance(pinned, str) and pinned.strip():
        normalized = ReplyLocalePolicy.normalize(pinned)
        if normalized is not None:
            return normalized
    return ReplyLocalePolicy.resolve(user_text=resolved_user_text(state))


def resolved_address_formality(state: AgentGraphState) -> AddressFormality:
    """Register the user's own words proved this turn, or ``unset`` (C4).

    One accessor for every deterministic renderer: the writer's greeting/identity cards and
    the graph's identity node must read the same ``TurnState`` field the prompt block reads,
    so a copy variant can never disagree with ``ADDRESS FORMALITY``.
    """
    turn_state = state.get("turn_state")
    if turn_state is None:
        return "unset"
    return turn_state.address_formality


def routing_intent(state: AgentGraphState) -> EffectiveRoutingIntent | None:
    """ContinuityPolicy result (single source of truth when present)."""
    return state.get("routing_intent")


def ensure_routing_intent(state: AgentGraphState) -> EffectiveRoutingIntent:
    """Возвращает routing_intent или вычисляет ContinuityPolicy на лету."""
    existing = routing_intent(state)
    if existing is not None:
        return existing
    from palatium_ai.application.services.sed_session import resolve_has_sed_session

    ctx = state.get("contextualization")
    classification = state.get("classification")
    user_text = state.get("user_text")
    session_org_id = (state.get("org_id") or "").strip() or None
    task_state = state.get("task_state")
    active_goal = task_state.user_goal if task_state is not None and task_state.is_open else None
    return ContinuityPolicy.resolve(
        contextualizer=ctx.output if ctx is not None else None,
        dialog=state.get("dialog_window"),
        raw_intent=classification.output if classification is not None else None,
        has_turn_attachments=has_attachment_context(state),
        user_text=user_text if isinstance(user_text, str) else None,
        has_thread_files=bool(state.get("has_thread_files")),
        session_org_id=session_org_id,
        has_sed_session=resolve_has_sed_session(org_id=session_org_id),
        active_goal=active_goal,
    )


def attachment_context(state: AgentGraphState) -> AttachmentTurnContext | None:
    """Typed attachment state for this turn (Level 0); None on legacy checkpoints."""
    ctx = state.get("attachment_context")
    return ctx if isinstance(ctx, AttachmentTurnContext) else None


def attachment_blocks(state: AgentGraphState) -> tuple[AttachmentContextBlock, ...]:
    """Blocks that made it into this turn; empty when nothing was attached."""
    ctx = attachment_context(state)
    return ctx.blocks if ctx is not None else ()


def turn_image_parts(state: AgentGraphState) -> tuple[ImagePart, ...]:
    """Images admitted for this turn; empty when none (or a legacy checkpoint).

    A single read for every worker node: the admission decision is made once at graph
    entry, so the researcher and the analyst can never see a different set (ADR 0007).
    """
    return tuple(state.get("image_parts") or ())


def turn_document_parts(state: AgentGraphState) -> tuple[DocumentPart, ...]:
    """Citeable text attachments admitted for this turn (W3a); empty when none."""
    return tuple(state.get("document_parts") or ())


def has_attachment_context(state: AgentGraphState) -> bool:
    """True when the turn carries attachments — derived from blocks, not text search.

    ``untrusted_context`` stays a fallback only for old checkpoint states that
    predate ``attachment_context``; the presence of blocks is the contract.
    """
    if attachment_blocks(state):
        return True
    ctx = attachment_context(state)
    if ctx is not None:
        return False
    return bool((state.get("untrusted_context") or "").strip())


def resolved_prior_assistant_content(state: AgentGraphState) -> str | None:
    """Prior text from ContinuityPolicy; dialog fallback only when intent is absent.

    When ``routing_intent`` is present, ``prior_context`` is authoritative — including
    ``None`` after ContinuityPolicy clears prior on a new upload. Falling back to the
    last assistant turn would re-inject the previous file's answer next to the new
    fence (cross-file bleed, 055). Turn fences in ``untrusted_context`` own evidence
    for the same reason — but only while uploads are *in scope* for the ask. With
    ``attachment_focus=none`` (or social/clarify detach) the fence is withheld from
    prompts, so prior must still flow for dialog/identity asks (Context Circulation).

    ``trust_prior_for_workers=False`` does not silence the excerpt here — Critic and
    Formatter still need dialog continuity (context circulation). Workers read prior
    through ``resolved_worker_prior_assistant_content``, which honours the trust axis.
    """
    # A fresh upload turn owns evidence via the fence — clear leftover prior so the
    # previous file's answer cannot bleed in (055). Content transforms (expand /
    # shorten / rewrite) are the exception: prior *is* the material being rewritten,
    # and ExpandAnswerPolicy needs it alongside the sticky fence.
    transform = resolved_transformation(state)
    content_transform = transform in {"expand", "shorten", "rewrite"}
    if has_attachment_context(state) and _uploads_in_scope(state) and not content_transform:
        return None
    intent = routing_intent(state)
    if intent is not None:
        prior = intent.prior_context
    else:
        ctx = state.get("contextualization")
        prior = ContinuityPolicy.prior_assistant_content(
            ctx.output if ctx is not None else None,
            state.get("dialog_window"),
        )
    if prior is None:
        return None
    budget = _prompt_budget(state)
    # Worker-trusted prior often holds pasted user documents — do not clip to chat excerpt.
    max_chars = budget.prior_excerpt_max_chars
    if intent is not None and intent.trust_prior_for_workers:
        max_chars = max(max_chars, budget.worker_summary_max_chars)
    return compress_worker_context(
        prior,
        max_chars=max_chars,
        label="prior",
    )


def resolved_worker_prior_assistant_content(state: AgentGraphState) -> str | None:
    """Prior as worker evidence; withheld when Continuity distrusts it (055).

    ``trust_prior_for_workers=False`` means the turn stands on its own: a leftover
    clarify-slot excerpt must not reach a worker as ``previous_answer``, or a
    self-contained paste answers against a stale refusal.

    A file-bound ask (``thread_file`` / doc-role noun) with no transform axis answers
    from the file, not from the last passport: shipping the prior body as
    ``previous_answer`` made Researcher echo the same analysis on a different ask
    (live 2026-12-01: «полный разбор» → «тезисный анализ» → same passport).
    Format/expand/shorten/rewrite still receive prior — that *is* their material.
    """
    intent = routing_intent(state)
    if intent is not None and not intent.trust_prior_for_workers:
        return None
    if intent is not None and _file_ask_must_not_reuse_prior_answer(intent, state):
        return None
    return resolved_prior_assistant_content(state)


def _file_ask_must_not_reuse_prior_answer(intent: EffectiveRoutingIntent, state: AgentGraphState) -> bool:
    """True when this turn owes a fresh file answer, not a reshape of the last one."""
    from palatium_ai.domain.policies.file_reference import FileReferencePolicy

    if intent.task_kind == "response_formatting" or intent.continuation_kind == "format" or intent.transformation != "none":
        return False
    if intent.file_reference == "thread_file":
        return True
    return FileReferencePolicy.ask_engages_file_identity(resolved_user_text(state))


def resolved_refers_to_prior(state: AgentGraphState) -> bool:
    """True when Continuity/Contextualizer bound this ask to prior dialog.

    The writer of a prior-bound turn reads the dialog as whole turns; a turn that is not
    prior-bound sees only the open-thread fact. Prefer the Contextualizer's own flag;
    fall back to a prior-bound continuation kind. A spoken ``social_conversation`` turn
    in an open thread is prior-bound by construction: it has no worker draft, so the
    dialog is the only material it can answer from.
    """
    contextualization = state.get("contextualization")
    output = contextualization.output if contextualization is not None else None
    if output is not None and bool(output.refers_to_prior):
        return True
    intent = routing_intent(state)
    if intent is None:
        return False
    if intent.continuation_kind in {"answer", "format"} and (
        intent.trust_prior_for_workers or bool((intent.prior_context or "").strip())
    ):
        return True
    # Social with an open thread: the dialog is the only material the turn has.
    if intent.task_kind == "social_conversation":
        window = state.get("dialog_window")
        if window is not None and any(getattr(turn, "role", "") == "assistant" for turn in getattr(window, "turns", ())):
            return True
    return False


def resolved_continuation_kind(state: AgentGraphState) -> ContinuationKind | None:
    """Contextualizer / policy continuation kind."""
    intent = routing_intent(state)
    if intent is not None:
        return intent.continuation_kind
    ctx = state.get("contextualization")
    if ctx is None or ctx.output is None:
        return None
    return ctx.output.continuation_kind


def resolved_revision_feedback(state: AgentGraphState) -> str | None:
    """Human quality-reject feedback for worker revision pass, if any."""
    raw = state.get("revision_feedback")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()[:4_000]
    return None


def resolved_thread_id(state: AgentGraphState) -> str:
    """Возвращает thread id с fallback на task id."""
    thread_id = state.get("thread_id")
    if isinstance(thread_id, str) and thread_id.strip():
        return thread_id
    return require_task_id(state)


def classification_result(state: AgentGraphState) -> IntentTaskResult:
    """Fail-closed read of classification (set before downstream nodes)."""
    classification = state.get("classification")
    if classification is None:
        raise ValueError("AgentGraphState.classification is required")
    return classification


def routing_result(state: AgentGraphState) -> SupervisorTaskResult | None:
    """Возвращает routing result, если он есть."""
    return state.get("routing")


def resolved_task_kind(state: AgentGraphState) -> TaskKind:
    """Task kind из ContinuityPolicy (не raw Intent)."""
    return ensure_routing_intent(state).task_kind


def classified_task_kind(state: AgentGraphState) -> TaskKind | None:
    """Raw Intent label, before Continuity remaps it (post-classifier edges read this)."""
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    return output.task_kind if output is not None else None


def resolved_task_class(state: AgentGraphState) -> TaskClass:
    """What the person asked for (P9 C2, SPEC-009), raw from the classifier.

    The label travels *with* its own confidence: trust is decided once, by
    ``TaskClassPolicy``, so no branch re-invents a threshold. An absent output, an
    unknown string or a replay fixture resolves to ``general_task`` — the safe path.
    """
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    value = getattr(output, "task_class", None) if output is not None else None
    return value if isinstance(value, str) and value in TASK_CLASSES else TASK_CLASS_DEFAULT


def resolved_task_class_confidence(state: AgentGraphState) -> float:
    """Confidence of the ``task_class`` label alone; ``0.0`` when it was not supplied."""
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    value = getattr(output, "task_class_confidence", None) if output is not None else None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return min(1.0, max(0.0, float(value)))
    return 0.0


def turn_policy(state: AgentGraphState) -> TurnPolicy:
    """The ``policy.yaml`` row governing this turn (SPEC-004 §4).

    One read for writer/grounding/routing: a node that branches on ``if task_kind == …``
    is the defect this selector removes — the table is the single place a route is edited.
    """
    from palatium_ai.application.orchestration import policy

    return policy.turn_policy(resolved_task_kind(state))


def resolved_transformation(state: AgentGraphState) -> TransformationKind:
    """Transformation axis from ContinuityPolicy (none/restructure/expand/shorten/rewrite)."""
    return ensure_routing_intent(state).transformation


def resolved_requires_mcp(state: AgentGraphState) -> bool:
    """MCP flag из ContinuityPolicy."""
    return ensure_routing_intent(state).requires_mcp


def requires_user_choice(state: AgentGraphState) -> bool:
    """Exclusive selection axis from ContinuityPolicy (HITL cards, not text menus)."""
    return ensure_routing_intent(state).requires_user_choice


def underspecification_kind(state: AgentGraphState) -> str:
    """Form of incompleteness from ContinuityPolicy."""
    return ensure_routing_intent(state).underspecification_kind


def resolved_candidate_capabilities(state: AgentGraphState) -> tuple[str, ...]:
    """Capabilities из ContinuityPolicy."""
    return ensure_routing_intent(state).candidate_capabilities


def resolved_file_reference(state: AgentGraphState) -> str:
    """File-reference axis from Continuity (none/thread_file, 055)."""
    return str(ensure_routing_intent(state).file_reference)


def resolved_answer_source(state: AgentGraphState) -> str:
    """Answer world from Continuity (ADR 0032 / SPEC-008)."""
    return str(ensure_routing_intent(state).answer_source)


def resolved_attachment_scope(state: AgentGraphState) -> str:
    """Plurality axis from Continuity (auto/all/single) with Intent fallback.

    ``all`` on a thread-file ask means "every file of this dialog": the worker reads
    them one by one instead of refusing with an ambiguity (055). Continuity may
    promote ``all`` for living multi-file compare when Intent left ``auto``.

    Fail-soft: finalize / contract fixtures may lack a full Continuity axis or
    classification — never raise; fall back to ``ATTACHMENT_SCOPE_DEFAULT``.
    """
    from palatium_ai.domain.policies.types import ATTACHMENT_SCOPE_DEFAULT

    routing = routing_intent(state)
    if routing is not None:
        scope = getattr(routing, "attachment_scope", None)
        if scope is not None:
            return str(scope)
    classification = state.get("classification")
    if classification is not None:
        output = getattr(classification, "output", None)
        scope = getattr(output, "attachment_scope", None) if output is not None else None
        if scope is not None:
            return str(scope)
    return ATTACHMENT_SCOPE_DEFAULT


def resolved_grounding(state: AgentGraphState) -> GroundingMode:
    """Grounding mode from Continuity, raised to the table's floor (I2, SPEC-004 §4).

    The policy row is a floor, never a ceiling: a classifier that marked the ask
    ``required`` keeps that even when the row says ``optional``. Lowering it here is how
    the logged turn reached ``reason_only`` over a document (SPEC-004 §1).
    """
    from palatium_ai.application.orchestration import policy

    routing = routing_intent(state)
    if routing is None:
        from palatium_ai.domain.policies.types import GROUNDING_DEFAULT

        return GROUNDING_DEFAULT
    floor = policy.grounding_floor(routing.task_kind, resolved_attachment=_has_resolved_attachment(state))
    return _stronger_grounding(routing.grounding, floor)


#: ``none < optional < required`` — the one order both the table and Intent are read in.
_GROUNDING_STRENGTH: dict[GroundingMode, int] = {"none": 0, "optional": 1, "required": 2}


def _stronger_grounding(left: GroundingMode, right: GroundingMode) -> GroundingMode:
    return left if _GROUNDING_STRENGTH[left] >= _GROUNDING_STRENGTH[right] else right


def _has_resolved_attachment(state: AgentGraphState) -> bool:
    """True when the turn targets a file it can read: a fence or a thread-file re-read.

    The overlay needs the *resolved* attachment, not the word «файл» — a chat paste is not
    a document, and raising grounding for it would send a documentless ask to retrieval.
    """
    routing = routing_intent(state)
    return bool(attachment_blocks(state)) or (routing is not None and routing.file_reference == "thread_file")


def resolved_grounding_reason(state: AgentGraphState) -> str:
    """Grounding rationale from Continuity."""
    routing = routing_intent(state)
    if routing is None:
        return ""
    return routing.grounding_reason or ""


def resolved_response_shape(state: AgentGraphState) -> ResponseShape:
    """Answer-body form from Continuity (``auto`` when the user named none)."""
    routing = routing_intent(state)
    if routing is None:
        return RESPONSE_SHAPE_DEFAULT
    return routing.response_shape


def resolved_reasoning(state: AgentGraphState) -> str:
    """Reasoning: ContinuityPolicy, иначе raw Intent."""
    intent = routing_intent(state)
    if intent is not None:
        return intent.reasoning
    classification = classification_result(state)
    return classification.output.reasoning if classification.output is not None else "No reasoning"


def suppress_intent_hitl(state: AgentGraphState) -> bool:
    """Return whether Intent requires_review must not seed Formatter HITL."""
    return ensure_routing_intent(state).suppress_intent_hitl


def resolved_route(state: AgentGraphState) -> WorkerRoute:
    """Возвращает route supervisor-а или fallback."""
    routing = routing_result(state)
    return routing.output.route if routing is not None and routing.output is not None else "clarification"


def resolved_route_plan(state: AgentGraphState) -> str:
    """Возвращает route plan supervisor-а или fallback."""
    routing = routing_result(state)
    return routing.output.plan if routing is not None and routing.output is not None else "No route plan"


def resolved_worker_summary(state: AgentGraphState) -> str | None:
    """This turn's authored worker draft — never a silent alias of dialog prior.

    Continuity may *trust* prior as evidence (``prior_context`` / ``previous_answer``).
    That must not relabel the last assistant body as ``worker_summary``: Formatter
    fast-path and worker_writer treat summary as *this* turn's deliverable and ship
    it verbatim for a new ask (alive wrong-context). Prior may author the summary
    only on an explicit format/transform axis.
    """
    execution = state.get("execution")
    if execution is not None and execution.output is not None:
        return _clip_worker_text(state, execution.output.summary)
    intent = ensure_routing_intent(state)
    if not intent.trust_prior_for_workers:
        return None
    if not _prior_may_author_worker_summary(intent):
        return None
    return _clip_worker_text(state, intent.prior_context)


def _prior_may_author_worker_summary(intent: EffectiveRoutingIntent) -> bool:
    """True when this turn's job is to reshape/re-emit the prior answer itself."""
    if intent.task_kind == "response_formatting":
        return True
    if intent.continuation_kind == "format":
        return True
    transformation = getattr(intent, "transformation", None) or "none"
    return transformation != "none"


def resolved_worker_confidence(state: AgentGraphState) -> float | None:
    """Confidence of the last worker TaskResult, if any."""
    execution = state.get("execution")
    if execution is None:
        return None
    return float(execution.confidence)


def resolved_worker_result(state: AgentGraphState) -> WorkerResult | None:
    """The measured worker record on this turn, when the bridge produced one (SPEC-001 §5).

    One owner for the read: the Formatter's refusal path and the terminal budget answer
    (SPEC-007) both quote ``findings``/``missing`` from it, and a second copy of this
    ``getattr`` would let one of them quote a different object.
    """
    execution = state.get("execution")
    measured = getattr(execution, "worker_result", None) if execution is not None else None
    return measured if isinstance(measured, WorkerResult) else None


#: What the graph may do with a worker answer (SPEC-001 §4). ``revise`` belongs to the Critic's
#: bounded loop; this seam never returns it (see ``decide_after_worker``).
AnswerDisposition = Literal["answer", "revise", "clarify", "honest_refusal"]


def decide_after_worker(
    result: WorkerResult | None,
    *,
    grounding: GroundingMode,
    tool_evidence: bool = False,
) -> AnswerDisposition:
    """I2: ``grounding="required"`` with no verified evidence never answers (SPEC-001 §4).

    A branch of the graph, not a sentence in a prompt: "answer only from the file" is an
    instruction no model call can be trusted to honour, and the failure mode it hides — fluent
    prose over nothing — is exactly what this invariant forbids.

    Three boundaries are deliberate:

    * ``result is None`` means **not measured**, not "no evidence". Punishing it here would make
      the seam blame a file it never opened (I7); the turn was either grounded by retrieval (which
      has its own empty-result gate) or was never attached to a file.
    * ``tool_evidence`` means the worker read a live system through an MCP read tool and the answer
      is woven from that payload (G12). The evidence exists; it is simply not quote-anchored in a
      file we opened, so no text finding is minted for it (I3 stays intact). Empty payloads never
      reach here — the MCP path returns ``soft_empty_output`` for those.
    * ``revise`` is never returned. A retry without new evidence is the loop SPEC-001 §6 rejects;
      the Critic's ``max_revisions`` owns the case where a revision can actually add something.
    """
    if grounding != "required":
        return "answer"
    if result is None:
        return "answer"
    if result.findings:
        return "answer"
    if tool_evidence:
        return "answer"
    if result.status == "needs_clarification":
        return "clarify"
    return "honest_refusal"


def resolved_evidence_excerpts(state: AgentGraphState) -> tuple[str, ...]:
    """Evidence bodies the worker wrote this answer over (turn inputs for 020).

    Critic needs them as allowed PII sources: a contract phone number the user asked
    us to summarize is a quotation, not an invented leak (constitution article).
    """
    execution = state.get("execution")
    output = getattr(execution, "output", None) if execution is not None else None
    excerpt = str(getattr(output, "evidence_excerpt", "") or "").strip()
    return (excerpt,) if excerpt else ()


def resolved_critic_summary(state: AgentGraphState) -> str | None:
    """Возвращает summary critic-а, если он был."""
    critic = state.get("critic")
    return critic.output.summary if critic is not None and critic.output is not None else None


def resolved_context_packet(
    state: AgentGraphState,
    *,
    fallback_strategy: ExecutionStrategy,
    fallback_rationale: str,
) -> ContextPacket:
    """Возвращает ContextPacket из context bundle или синтезирует fallback."""
    context_bundle = state.get("context_bundle")
    if context_bundle is not None and context_bundle.output is not None:
        packet = context_bundle.output.context_packet
    else:
        classification = classification_result(state)
        effective = ensure_routing_intent(state)
        packet = _CONTEXT_PACKET_FACTORY.from_state(
            task_id=classification.task_id,
            user_text=resolved_user_text(state),
            classification=classification,
            routing=routing_result(state),
            fallback_strategy=fallback_strategy,
            fallback_rationale=fallback_rationale,
            effective_task_kind=effective.task_kind,
            effective_requires_mcp=effective.requires_mcp,
            effective_capabilities=effective.candidate_capabilities,
            answer_source=effective.answer_source,  # Literal registry (017)
        )
    packet = _with_untrusted_context(packet, state)
    return _with_uncertainty_disposition(packet, state)


def resolved_uncertainty_disposition(state: AgentGraphState) -> ResolvedUncertaintyDisposition | None:
    """§4 disposition attached post-Continuity on Intent (never raw unknown)."""
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    disposition = getattr(output, "uncertainty_disposition", None)
    allowed: frozenset[ResolvedUncertaintyDisposition] = frozenset(
        {"clarification", "default_with_mark", "honest_refusal", "proceed"}
    )
    if not isinstance(disposition, str):
        return None
    # Narrow via membership in the closed Literal set (010) — not getattr Any.
    for candidate in allowed:
        if disposition == candidate:
            return candidate
    return None


def resolved_uncertainty_reason(state: AgentGraphState) -> str:
    """Machine reason paired with disposition (Critic justification)."""
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    reason = getattr(output, "uncertainty_reason", "") if output is not None else ""
    return reason if isinstance(reason, str) else ""


def _with_uncertainty_disposition(packet: ContextPacket, state: AgentGraphState) -> ContextPacket:
    """Merge Intent disposition + reason onto packet when weaving omitted them."""
    disposition = resolved_uncertainty_disposition(state)
    reason = resolved_uncertainty_reason(state)
    updates: dict[str, object] = {}
    if disposition is not None and packet.uncertainty_disposition != disposition:
        updates["uncertainty_disposition"] = disposition
    if reason and packet.uncertainty_reason != reason:
        updates["uncertainty_reason"] = reason
    if not updates:
        return packet
    return packet.model_copy(update=updates)


def _with_untrusted_context(packet: ContextPacket, state: AgentGraphState) -> ContextPacket:
    """Attach this turn's fenced attachment text to the packet.

    The ContextWeaver builds the packet before attachments are resolved, so the
    block is merged here — the single place every consumer (researcher, critic,
    formatter) reads the packet from. Text arrives already fenced by
    AttachmentService; it is only budgeted, never re-wrapped or unwrapped (020).

    The Intent Guard applies here and nowhere else: when the ask explicitly disowns
    this turn's uploads (or cannot target them at all), the fence is withheld from
    every prompt, so the answer cannot quote a document the user set aside (055).
    """
    untrusted = (state.get("untrusted_context") or "").strip()
    if not untrusted:
        return packet
    if not _uploads_in_scope(state):
        logger.info(
            "attachment.prompt_detached",
            task_id=state.get("task_id"),
            thread_id=state.get("thread_id"),
            reason=AttachmentPromptPolicy.detach_reason(
                task_kind=resolved_task_kind(state),
                focus=resolved_attachment_focus(state),
            ),
        )
        return packet.model_copy(update={"untrusted_context": ""})
    budgeted = budget_untrusted_text(untrusted, max_chars=_prompt_budget(state).untrusted_context_max_chars)
    return packet.model_copy(update={"untrusted_context": budgeted})


def _uploads_in_scope(state: AgentGraphState) -> bool:
    """Intent Guard: typed axes decide whether the turn's files belong in the prompt."""
    if AttachmentPromptPolicy.includes_uploads(
        task_kind=resolved_task_kind(state),
        focus=resolved_attachment_focus(state),
    ):
        return True
    # Elliptical expand/shorten/rewrite over sticky prior attachments: Intent often
    # leaves attachment_focus=none, which would strip the fence and silence
    # ExpandAnswerPolicy. Keep the rehydrated body when a content transform is live.
    transform = resolved_transformation(state)
    if transform in {"expand", "shorten", "rewrite"} and (state.get("untrusted_context") or "").strip():
        return True
    # N4: «продолжай» describes the shell, not the task. When an open TaskState goal was
    # formed over the sticky file and Continuity reads the turn as an answer to that goal,
    # focus=none would withhold the only evidence the continuation is about.
    return _continuation_holds_uploads(state)


def _continuation_holds_uploads(state: AgentGraphState) -> bool:
    """An answer-shaped continue shell over an open goal keeps the sticky fence."""
    from palatium_ai.domain.turn.task_state import TaskState, TaskStatePolicy

    task_state = state.get("task_state")
    if not isinstance(task_state, TaskState) or not task_state.is_open:
        return False
    raw_user = state.get("user_text") or ""
    if not TaskStatePolicy.is_continue_shell(raw_user):
        return False
    routing = state.get("routing_intent")
    return routing is not None and getattr(routing, "continuation_kind", "") in {"answer", "format"}


def uploads_in_scope(state: AgentGraphState) -> bool:
    """Public Intent-Guard read: are this turn's uploads part of the ask?"""
    return _uploads_in_scope(state)


def resolved_attachment_focus(state: AgentGraphState) -> AttachmentFocus:
    """Ask-vs-uploads axis; absent/labelled-unknown keeps the default (fail-closed)."""
    classification = state.get("classification")
    output = classification.output if classification is not None else None
    focus = getattr(output, "attachment_focus", None)
    return focus if focus in {"current_uploads", "none"} else ATTACHMENT_FOCUS_DEFAULT


def selected_strategy(state: AgentGraphState) -> ExecutionStrategy:
    """Возвращает выбранную execution strategy после ContextWeaver."""
    from palatium_ai.application.orchestration import policy

    context_bundle = state.get("context_bundle")
    if context_bundle is None or context_bundle.output is None:
        # A turn the table answers without a weaver has no bundle to read the strategy
        # from. Today that is only ``memory_lookup`` (SPEC-004 §4): labelling it
        # ``reason_only`` would tell HITL/metrics a worker reasoned over evidence it never
        # had. Other deterministic rows keep the legacy fallback — their labelling is a
        # separate contract, not a silent side effect of this adoption.
        classification = state.get("classification")
        output = classification.output if classification is not None else None
        if output is not None:
            table = policy.shipped_policy()
            if output.task_kind in table.intents and table.intents[output.task_kind].strategy == "memory_lookup":
                return "memory_lookup"
        # Fail-open to reason_only; ContinuityPolicy/Supervisor own real clarify.
        return "reason_only"
    return context_bundle.output.execution_bundle.selected_strategy


def execution_plan_steps(state: AgentGraphState) -> tuple[ToolExecutionPlan, ...]:
    """Execution steps from ContextWeaver bundle (empty if weaving not run)."""
    context_bundle = state.get("context_bundle")
    if context_bundle is None or context_bundle.output is None:
        return ()
    return context_bundle.output.execution_bundle.steps
