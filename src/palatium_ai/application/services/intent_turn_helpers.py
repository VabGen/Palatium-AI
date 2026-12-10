# src/palatium_ai/application/services/intent_turn_helpers.py

"""Shared helpers for intent graph runs and HITL resume (no I/O orchestration)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.redact import redact_text
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.prompting.fences import sanitize_user_text
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentRevision, document_content_hash, document_revision
from palatium_ai.domain.memory.profile_facts import coerce_profile_slot
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.extract_admission import (
    PROFILE_CAPTURE_REASON_PREFIX,
    PROFILE_SLOT_REASON_PREFIX,
    ExtractAdmissionPolicy,
)
from palatium_ai.domain.policies.turn_input import require_ask_fits_prose_limit, require_turn_words

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.state import AgentGraphState
    from palatium_ai.application.services.memory_extract import MemoryExtractService

logger = get_logger(__name__)

#: Payload schema tag for persisted assistant turns. History readers must keep treating
#: unknown tags as "no structured document" instead of guessing a shape.
ASSISTANT_TURN_SCHEMA = "assistant_turn_v1"

#: Transcript text for a turn that produced no answer (F25). A dialog turn cannot be empty
#: (``DialogTurn.content`` is ``min_length=1``) and must not carry the machine ``error``
#: code: the marker says "there was no answer" to the next turn's model, and the client
#: paints its own copy when a hydrated turn has no document.
EMPTY_ASSISTANT_TURN = "(empty assistant response)"

PENDING_ATTACHMENT_IDS_KEY = "pending_attachment_ids"


def serialize_pending_attachment_ids(attachment_ids: list[UUID] | tuple[UUID, ...]) -> str:
    """Encode UUIDs for session.context (server control plane)."""
    return ",".join(str(item) for item in attachment_ids)


def parse_pending_attachment_ids(raw: object) -> list[UUID]:
    """Decode comma-separated UUIDs from session.context; skip invalid tokens."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    parsed: list[UUID] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            parsed.append(UUID(token))
        except ValueError:
            continue
    return parsed


async def write_audit(*, conversation_id: str, event: str, metadata: dict[str, str]) -> None:
    """Записывает событие в аудит."""
    logger = get_audit_logger()
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    await logger.append_async(
        timestamp=timestamp,
        conversation_id=conversation_id,
        event=event,
        metadata=metadata,
    )


def resolved_turn_kind(final_state: AgentGraphState) -> str:
    """Task kind of the finished turn (routing intent wins over raw classification)."""
    routing_intent = final_state.get("routing_intent")
    if routing_intent is not None:
        return str(routing_intent.task_kind)
    classification = final_state.get("classification")
    if isinstance(classification, IntentTaskResult) and classification.output is not None:
        return str(classification.output.task_kind)
    return "clarification_needed"


async def enqueue_turn_extract(
    consolidation: MemoryExtractService | None,
    final_state: AgentGraphState,
    *,
    thread_id: str,
    task_id: str,
    user_id: str | None,
    org_id: str | None,
) -> str:
    """Enqueue sleep-time extract only when the turn holds something recallable (060).

    One job = one MemoryKeeper LLM call over the last dialog window, so admission is
    a domain decision (``ExtractAdmissionPolicy``), not ``status == "success"`` —
    otherwise every "спасибо" pays for a frontier-tier extraction (080).
    Returns the decision reason for callers that log/assert it.
    """
    from palatium_ai.application.orchestration import selectors as orch_selectors

    if consolidation is None:
        return "disabled"
    task_kind = resolved_turn_kind(final_state)
    strategy = orch_selectors.selected_strategy(final_state)
    use_memory = bool(final_state.get("use_memory", True))
    slot_answer = final_state.get("profile_slot_answer")
    resolved_slot = None
    if isinstance(slot_answer, dict):
        resolved_slot = coerce_profile_slot(slot_answer.get("slot"))
    admission = ExtractAdmissionPolicy.decide(
        task_kind=task_kind,
        strategy=strategy,
        use_memory=use_memory,
        # The user's own words only: a stated name/locale/org is the one fact the axes deny
        # and a later turn cannot rebuild (SPEC-005 §11 п.1). Attachment text never lands here.
        user_text=str(final_state.get("user_text") or ""),
        # A slot the resolver read from our own question is a stated fact even without a
        # signal phrase (owner X2). It is already stored; extract may still learn the rest.
        slot_answer=resolved_slot,
    )
    if admission.admit:
        if admission.reason.startswith(PROFILE_CAPTURE_REASON_PREFIX):
            logger.info(
                "memory_extract.profile_capture",
                slot=admission.reason.removeprefix(PROFILE_CAPTURE_REASON_PREFIX),
                task_kind=task_kind,
                strategy=strategy,
                thread_id=thread_id,
                task_id=task_id,
            )
        elif admission.reason.startswith(PROFILE_SLOT_REASON_PREFIX):
            logger.info(
                "memory_extract.profile_slot_answer",
                slot=admission.reason.removeprefix(PROFILE_SLOT_REASON_PREFIX),
                task_kind=task_kind,
                strategy=strategy,
                thread_id=thread_id,
                task_id=task_id,
            )
        else:
            # A plain admit used to log nothing, so a window full of ordinary admissions
            # read as "admission was never consulted" in the H0 audit (T16 ``no_data``).
            # One row per admitted turn, with the reason, keeps the admit rate countable.
            logger.info(
                "memory_extract.admitted",
                reason=admission.reason,
                task_kind=task_kind,
                strategy=strategy,
                thread_id=thread_id,
                task_id=task_id,
            )
        await consolidation.enqueue(
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
        )
        return admission.reason
    agent_metrics.record_memory_extract_skipped(reason=admission.reason)
    logger.info(
        "memory_extract.skipped",
        reason=admission.reason,
        task_kind=task_kind,
        strategy=strategy,
        thread_id=thread_id,
        task_id=task_id,
    )
    return admission.reason


def tenant_budget_key(*, user_id: str | None, org_id: str | None, thread_id: str) -> str:
    """Stable tenant key for daily cost accounting."""
    if user_id and user_id.strip():
        return user_id.strip()
    if org_id and org_id.strip():
        return f"org:{org_id.strip()}"
    return f"thread:{thread_id}"


def sanitize_turn_text(text: str, *, attachment_count: int) -> str:
    """The one funnel a human message passes before anything stores or prompts with it.

    Sanitise (``core/prompting``: look-alike brackets, default-ignorable code points,
    ``<<<`` runs) **then** require words (``domain/policies/turn_input``) **then** require
    that a document-sized ask arrived with a file. All three belong on this side of the
    boundary: a message with nothing left, or 5 000–32 000 characters of prose with no
    attachment, must fail before a session is touched or a token is spent (F27, 2026-12-07
    the 5k paste killed graph preparation with HTTP 500). Refusals carry a machine reason
    — the localized copy is the client's (``error.emptyMessage`` /
    ``error.longAskNeedsFile``), as with every other user-facing string since F25.

    ``attachment_count`` is the number of files the caller attached to *this* turn: the
    length rule is about the carrier, so one file is enough to let the prose through.

    Not applied to server-minted text (a HITL resume envelope): that path is not human
    input and must keep its markers (``intent_service`` — ``user_typed=False``).
    """
    sanitized = require_turn_words(sanitize_user_text(text))
    return require_ask_fits_prose_limit(sanitized, attachment_count=attachment_count)


def derive_session_title(text: str) -> str | None:
    """Build a stable human-readable title from the first user utterance.

    ``None`` when the utterance carries no words — whitespace, or a message made only of
    invisible code points that ``sanitize_user_text`` removes. ``None`` is "no title yet":
    the store keeps the column empty and the next message with words names the session
    (``touch_session`` only fills an empty title). The empty state already has an owner —
    the client catalog (``sidebar.untitled``, localised) — so inventing an English
    placeholder here put a literal into a non-English UI *and*, being truthy, froze the
    session under it: later messages could never name it (F26).
    """
    normalized = " ".join(text.split())
    if not normalized:
        return None
    return normalized[:80]


def response_preview(result: FormatterTaskResult) -> str:
    """Return a short preview of the latest formatted response for session context.

    A turn with no answer has no preview: the machine ``error`` is a reason code, and putting
    it here made the session context carry a code where a sentence belongs (F25).
    """
    if result.output is None:
        return ""
    return result.output.preview_text(200)


def assistant_turn_content(result: FormatterTaskResult) -> str:
    """Persist flattened assistant body for Contextualizer (not title-only preview).

    Protocol markup is stripped here too: this text becomes the next turn's assistant
    message, and a tag the model reads back is a tag it mirrors into the next answer
    (V1/S4). ``plain_text`` truncates first, so a cut tag is what the stripper sees —
    a truncated opener takes the rest of its line, which is the documented rule.

    A turn that produced no answer persists the neutral marker, never ``result.error``
    (F25): the field is a reason code for logs, ``last_error`` and the repeat fuse, and a
    code read as the assistant's words is a code the model mirrors into the next answer —
    while the hydrated body showed the same string to the user as if it were the answer.
    """
    from palatium_ai.domain.policies.hitl_markup import strip_hitl_markup

    if result.output is None:
        if result.error:
            logger.warning("turn.assistant_content.no_document", error_code=result.error)
        return EMPTY_ASSISTANT_TURN
    return strip_hitl_markup(result.output.plain_text(4000))


def previous_assistant_document(window: DialogTurnWindow | None) -> ContentDocument | None:
    """Last persisted answer of the thread, if it is readable as a document.

    A malformed or legacy turn is skipped, not raised: an unreadable old answer is a
    missing diff base, never a failed turn (035). Used by revision diffs and by
    mechanical restructure (0-LLM layout reuse).
    """
    from pydantic import ValidationError

    if window is None:
        return None
    for turn in reversed(window.turns):
        if turn.role != "assistant" or not isinstance(turn.payload, dict):
            continue
        if turn.payload.get("schema") != ASSISTANT_TURN_SCHEMA:
            continue
        raw = turn.payload.get("document")
        if raw is None:
            continue
        try:
            return ContentDocument.model_validate(raw)
        except ValidationError:
            continue
    return None


def assistant_revision(
    result: FormatterTaskResult,
    window: DialogTurnWindow | None,
    *,
    revision_requested: bool,
) -> DocumentRevision | None:
    """Server-side diff against the previous answer — ids are hashes, never model output.

    ``revision_requested`` comes from ``RevisionPolicy`` (re-answer after rejection, or a
    transform of the prior answer). Identical output is not a revision: a re-render must
    not claim a diff of nothing.
    """
    if not revision_requested or result.output is None:
        return None
    previous = previous_assistant_document(window)
    if previous is None:
        return None
    if document_content_hash(previous) == document_content_hash(result.output):
        return None
    return document_revision(previous, result.output)


def turn_revision(
    result: FormatterTaskResult,
    final_state: AgentGraphState,
) -> DocumentRevision | None:
    """Diff of this turn against the previous answer — the only entry point for callers.

    The *decision* (``RevisionPolicy``) and the *computation* (``document_revision``)
    each live in one place; callers must not re-assemble the axes themselves, otherwise
    the persisted payload and the live response could disagree about what a revision is.
    """
    from palatium_ai.application.orchestration import selectors as orch_selectors
    from palatium_ai.domain.policies.revision import RevisionPolicy

    return assistant_revision(
        result,
        final_state.get("dialog_window"),
        revision_requested=RevisionPolicy.continues_prior_document(
            revision_feedback=orch_selectors.resolved_revision_feedback(final_state),
            transformation=orch_selectors.resolved_transformation(final_state),
        ),
    )


@dataclass(frozen=True, slots=True)
class FinalizedTurn:
    """One persisted assistant turn: the agent result and the server-computed diff.

    ``revision`` cannot live on ``FormatterTaskResult`` (030: the agent returns its own
    output, not store facts), yet every caller of a finalize step needs both — the SSE
    frame, the HITL resume envelope, the persisted payload. Returning the pair keeps a
    single computation and stops call sites from re-deriving "is this a revision?".

    ``response_shape`` rides here for the same reason (C2b): the live frame is built by
    the caller *after* finalize, and the artifact affordance is a client decision over
    this axis. Re-resolving it at the SSE site would make the frame and the persisted
    turn two sources of truth for one fact.

    ``answer_source`` / ``clarify_answer_source`` / ``attachment_scope`` are Continuity
    axes for composer chrome (ADR 0032 status, not a router). Same single-resolution
    rule as ``response_shape``.
    """

    result: FormatterTaskResult
    revision: DocumentRevision | None = None
    response_shape: str | None = None
    answer_source: str | None = None
    clarify_answer_source: bool = False
    attachment_scope: str | None = None


def _publishable_output(document: ContentDocument | None) -> tuple[ContentDocument | None, int]:
    """The document as the user receives it: protocol markup never survives publication.

    ``align_formatter_meta`` cleans every Formatter path, but a 0-LLM document that never
    enters that funnel (a clarify turn asks the worker's own sentence, S1) reaches the
    ``result`` frame and the persisted transcript as-is. Stripping here, in the one pair of
    helpers that build those two payloads, keeps them equal to each other and to the
    preview (``emit_content_document`` uses the same walk) — the same rule, one owner.

    Returns the document unchanged (same object) when nothing was stripped.
    """
    from palatium_ai.domain.policies.hitl_markup import clean_document

    if document is None:
        return None, 0
    return clean_document(document)


def _coerce_answer_source(raw: str | None) -> str | None:
    """Closed AnswerSource for wire/persist; absent when the caller declared nothing."""
    if raw is None:
        return None
    from palatium_ai.domain.types.axes import ANSWER_SOURCES

    token = raw.strip()
    if not token:
        return None
    return token if token in ANSWER_SOURCES else "none"


def _coerce_attachment_scope(raw: str | None) -> str | None:
    """Closed attachment_scope for wire/persist; absent when undeclared."""
    if raw is None:
        return None
    from palatium_ai.domain.types.axes import ATTACHMENT_SCOPES

    token = raw.strip()
    if not token:
        return None
    return token if token in ATTACHMENT_SCOPES else "auto"


def assistant_turn_payload(
    result: FormatterTaskResult,
    *,
    revision: DocumentRevision | None = None,
    response_shape: str | None = None,
    answer_source: str | None = None,
    clarify_answer_source: bool = False,
    attachment_scope: str | None = None,
) -> dict[str, object] | None:
    """Persist document + HITL card ids/meta for hydrate — never capability tokens.

    ``response_shape`` is the Intent axis (not ``meta.kind``): optional so older
    turns stay readable; when set, lint/backtest can join findings by form (wave 4).

    Continuity ``answer_source`` / ``attachment_scope`` follow the same optional rule
    for composer chrome (ADR 0032) — status of the chosen world, not a client toggle.
    """
    from palatium_ai.domain.hitl.choice_resume import hitl_card_public_dump
    from palatium_ai.domain.policies.shape import ShapeRecipePolicy

    if result.output is None and not result.hitl_cards:
        return None
    document, stripped = _publishable_output(result.output)
    if stripped:
        logger.warning("formatter.hitl.markup_stripped", surface="persisted_turn")
    payload: dict[str, object] = {
        "schema": ASSISTANT_TURN_SCHEMA,
        "document": document.model_dump(mode="json") if document is not None else None,
        "hitl_cards": [hitl_card_public_dump(card) for card in result.hitl_cards],
    }
    if revision is not None:
        payload["revision"] = revision.model_dump(mode="json")
    if response_shape is not None:
        payload["response_shape"] = ShapeRecipePolicy.coerce(response_shape)
    coerced_source = _coerce_answer_source(answer_source)
    if coerced_source is not None:
        payload["answer_source"] = coerced_source
    if clarify_answer_source:
        payload["clarify_answer_source"] = True
    coerced_scope = _coerce_attachment_scope(attachment_scope)
    if coerced_scope is not None:
        payload["attachment_scope"] = coerced_scope
    # A turn that ended on a SED auth code is replayable exactly once (owner step 1.8):
    # the marker is what lets the retry distinguish "fixable auth loss" from "erase a
    # finished answer". Any other error code stays out of the transcript payload.
    from palatium_ai.domain.mcp.tool_errors import sed_answer_key

    if result.error is not None and sed_answer_key(result.error) is not None:
        payload["error_code"] = result.error
    return payload


def stream_result_frame(
    result: FormatterTaskResult,
    *,
    task_id: str,
    thread_id: str,
    revision: DocumentRevision | None = None,
    response_shape: str | None = None,
    answer_source: str | None = None,
    clarify_answer_source: bool = False,
    attachment_scope: str | None = None,
) -> dict[str, object]:
    """Final SSE frame of a turn: the agent result plus the server-computed diff.

    ``revision`` rides here, not inside ``FormatterTaskResult``: the diff is produced at
    the persist boundary, not by the Formatter, and must not become part of the agent
    contract (030). Key is absent when the answer is not a revision, matching the
    persisted turn payload — one shape for live and hydrated turns.

    ``response_shape`` follows the same rule (C2b): the client's artifact affordance reads
    the declared form of the answer body, and a live turn must expose the axis the
    persisted turn already stores. Absent when the caller has no axis to declare, so an
    older client sees exactly the frame it saw before.

    Continuity ``answer_source`` / ``attachment_scope`` follow the same live/hydrate
    parity for composer chrome (ADR 0032).
    """
    from palatium_ai.domain.policies.shape import ShapeRecipePolicy

    document, stripped = _publishable_output(result.output)
    if stripped:
        logger.warning("formatter.hitl.markup_stripped", surface="result_frame")
        result = result.model_copy(update={"output": document})
    frame: dict[str, object] = {
        "event": "result",
        "task_id": task_id,
        "thread_id": thread_id,
        "result": result.model_dump(mode="json"),
    }
    if revision is not None:
        frame["revision"] = revision.model_dump(mode="json")
    if response_shape is not None:
        frame["response_shape"] = ShapeRecipePolicy.coerce(response_shape)
    coerced_source = _coerce_answer_source(answer_source)
    if coerced_source is not None:
        frame["answer_source"] = coerced_source
    if clarify_answer_source:
        frame["clarify_answer_source"] = True
    coerced_scope = _coerce_attachment_scope(attachment_scope)
    if coerced_scope is not None:
        frame["attachment_scope"] = coerced_scope
    return frame


def snapshot_awaits_resume(snapshot: object) -> bool:
    """Return whether checkpointer awaits Command(resume=...) for a tool interrupt."""
    interrupts = getattr(snapshot, "interrupts", None) or ()
    if interrupts:
        return True
    tasks = getattr(snapshot, "tasks", None) or ()
    for task in tasks:
        task_interrupts = getattr(task, "interrupts", None) or ()
        if task_interrupts:
            return True
    values = getattr(snapshot, "values", None)
    return bool(isinstance(values, dict) and values.get("__interrupt__"))


def extract_interrupt(state: object) -> dict[str, object] | None:
    """Read LangGraph `__interrupt__` payload when a node called interrupt()."""
    if not isinstance(state, dict):
        return None
    raw = state.get("__interrupt__")
    if not raw:
        return None
    items = raw if isinstance(raw, (list, tuple)) else (raw,)
    first = items[0] if items else None
    value = getattr(first, "value", first)
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    return None


def argument_preview(arguments: object) -> str:
    """Возвращает краткое представление аргументов для HITL (секреты redacted)."""
    if not isinstance(arguments, dict):
        return ""
    parts: list[str] = []
    for key, value in list(arguments.items())[:8]:
        display = redact_text(value) if isinstance(value, str) else repr(value)
        parts.append(f"{key}={display}")
    preview = ", ".join(parts)
    return redact_text(preview)
