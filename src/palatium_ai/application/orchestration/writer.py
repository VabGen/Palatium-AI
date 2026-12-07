# src/palatium_ai/application/orchestration/writer.py

"""Resolve the single answer writer for one turn (P1a, 055).

The decision is made once, before any worker runs, and stored in graph state so
every node paints under the same contract: the researcher must not stream a draft
that the Formatter will later own, and the Formatter must not call an LLM for a
document it only has to render.

Two keys, sticky by ``thread_id`` (``ANSWER_WRITER_MODE`` / ``ANSWER_WRITER_ROLLOUT_PCT``):
a thread keeps its writer for the whole dialog, so a rolling deploy cannot flip a
conversation into a second writer mid-answer.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING, Literal, NamedTuple

from palatium_ai.application.orchestration import selectors
from palatium_ai.application.orchestration.policy import DETERMINISTIC_EXHAUSTION_KINDS
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.core.config.settings import get_settings
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.rollout import is_in_rollout
from palatium_ai.domain.agents.evidence import (
    TEMPLATE_CONFIDENCE,
    CoverageWeights,
    WorkerResult,
    answer_confidence,
)
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.policies.answer_source import InformationNeed, information_need_for
from palatium_ai.domain.policies.presentation import (
    PresentationOwnershipDecision,
    PresentationOwnershipPolicy,
)
from palatium_ai.domain.policies.types import PRESENTATION_OWNER_DEFAULT

if TYPE_CHECKING:
    from palatium_ai.domain.content.content_document import ContentBlock, ContentDocument
    from palatium_ai.domain.memory.profile_facts import ProfileProjection
    from palatium_ai.domain.policies.dialog_correction import CorrectionSignal
    from palatium_ai.domain.policies.types import TaskKind
    from palatium_ai.domain.turn.state import AddressFormality

logger = get_logger(__name__)


def resolve_presentation_owner(state: AgentGraphState) -> PresentationOwnershipDecision:
    """Decide (and account for) the writer of this turn — safe default: formatter.

    The ``policy.yaml`` row is the ceiling (SPEC-004 §4): a row with ``writer: formatter``
    never hands the answer to a worker, and a row with no writer (deterministic turns)
    has no prose author at all. A worker row still passes through
    ``PresentationOwnershipPolicy`` so a composition request keeps its renderer — the
    policy says *who may* write; the request says *what* the answer must look like.
    """
    settings = get_settings().answer
    if settings.writer_mode != "worker":
        return PresentationOwnershipDecision(owner="formatter", reason="mode_formatter")
    row = selectors.turn_policy(state)
    if row.writer is None:
        return PresentationOwnershipDecision(owner="formatter", reason="policy_deterministic")
    if row.writer == "formatter":
        return PresentationOwnershipDecision(owner="formatter", reason="policy_formatter")
    thread_id = selectors.resolved_thread_id(state)
    if not is_in_rollout(thread_id, settings.writer_rollout_pct):
        return PresentationOwnershipDecision(owner="formatter", reason="rollout_excluded")
    return PresentationOwnershipPolicy.decide(
        task_kind=selectors.resolved_task_kind(state),
        transformation=selectors.resolved_transformation(state),
        requires_user_choice=selectors.requires_user_choice(state),
        underspecification_kind=selectors.underspecification_kind(state),
        candidate_capabilities=selectors.resolved_candidate_capabilities(state),
        revision_requested=selectors.resolved_revision_feedback(state) is not None,
        response_shape=selectors.resolved_response_shape(state),
    )


def decide_and_record(state: AgentGraphState) -> PresentationOwnershipDecision:
    """Resolve the writer once per turn and emit its metric/log (040)."""
    decision = resolve_presentation_owner(state)
    agent_metrics.record_answer_writer(owner=decision.owner, reason=decision.reason)
    logger.info(
        "answer.writer",
        # Two stages, one event: ``decision`` is written before an answer exists (who may
        # write); ``final`` (in the runner) carries the answer digest and the repeat series.
        stage="decision",
        writer=decision.owner,
        reason=decision.reason,
        thread_id=selectors.resolved_thread_id(state),
    )
    return decision


def current_owner(state: AgentGraphState) -> str:
    """Writer recorded on the turn, or the safe default when weaving never ran."""
    owner = state.get("presentation_owner")
    return owner if isinstance(owner, str) and owner else PRESENTATION_OWNER_DEFAULT


def renders_deterministic_social(state: AgentGraphState) -> bool:
    """Social voice is never our shipped template (ADR 0020 / alive 2026-12-01).

    Kept as a named predicate so the repeat fuse and older call sites keep a single
    answer: always ``False``. Exhausted social turns exit honestly
    (``budget_exhausted_writer: honest_exit``); live social turns are composed. A canned
    greeting or «Я на связи.» is not product voice.
    """
    _ = state
    return False


def render_budget_exhausted(
    state: AgentGraphState,
    *,
    profile: ProfileProjection | None = None,
) -> FormatterTaskResult | None:
    """The terminal answer owed when the turn ran out of model calls (SPEC-007 §3).

    The row decides *what* the turn owes (``policy.yaml`` is the single source,
    ``_exhaustion_problems`` only checks consistency); this module decides *how* each owed
    answer reads, per intent:

    * ``honest_exit`` — the answer is written by a worker, so an unfinished answer is
      *partial*: it names what was confirmed and what was missing and asserts nothing else.
      Confidence is the measurement (``Coverage.confidence``), never a literal: an exit over
      five proven findings is not a zero-confidence answer;
    * ``deterministic`` — only the three rows whose answer exists without any work
      (``DETERMINISTIC_EXHAUSTION_KINDS``): the stored identity fact for «как меня зовут?»,
      a capability card, a clarification card. Social is composed (ADR 0020) and exits
      honestly when exhausted — never with a canned greeting;
    * intent unknown — the turn lost its budget before classification, so it owes an honest
      exit naming the missing classification. A guessed intent (``clarification_needed`` is
      what ``ContinuityPolicy`` falls back to) would answer a question nobody asked.

    No model call happens here and none may be added: buying one more completion to explain
    that completions ran out is the inflation I12 forbids. The renderer lives with the single
    writer (this module) so a second writer is never introduced for the failure path (I11).
    """
    axis = state.get("budget_exhausted")
    if not axis:
        return None
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document

    locale = selectors.resolved_response_locale(state)
    answer = _terminal_answer(state, locale=locale, profile=profile)
    if not answer.blocks:
        # No copy for this locale is a defect, not an answer: fail closed with no document
        # rather than paint an empty card the user cannot interpret (I7).
        logger.error("answer.budget_exhausted_no_copy", locale=locale, axis=axis)
        return None

    document = _template_document(locale=locale, blocks=answer.blocks, confidence=answer.confidence)
    emit_content_document(document)
    return FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="formatter",
        status=answer.status,
        confidence=answer.confidence,
        requires_review=False,
        output=document,
        error=f"budget_exhausted:{axis}",
    )


def render_social_greeting(
    state: AgentGraphState,
    *,
    profile: ProfileProjection | None = None,
) -> FormatterTaskResult | None:
    """Removed as product voice (ADR 0020 / alive 2026-12-01).

    Social turns are composed; exhausted social turns exit honestly; a meta leak keeps
    the body under review instead of swapping in «Я на связи.». The symbol remains so
    call sites fail closed to ``None`` rather than inventing a second greeting path (I11).
    """
    _ = state, profile
    logger.error("answer.social_greeting_retired")
    return None


def _template_document(
    *,
    locale: str,
    blocks: tuple[ContentBlock, ...],
    confidence: float,
) -> ContentDocument:
    """One constructor for every template answer — no second document shape (050)."""
    from palatium_ai.domain.content import ContentDocument
    from palatium_ai.domain.content.content_document import DocumentMeta

    return ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=blocks,
        actions=(),
        meta=DocumentMeta(
            confidence=confidence,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )


class _TerminalAnswer(NamedTuple):
    """Blocks + the status and confidence they support (no decision left at the call site)."""

    blocks: tuple[ContentBlock, ...]
    status: Literal["success", "partial"]
    confidence: float


def _terminal_answer(
    state: AgentGraphState,
    *,
    locale: str,
    profile: ProfileProjection | None,
) -> _TerminalAnswer:
    """Which answer the turn owes — one ordered decision, pinned by a priority test.

    Order: unclassified ⇒ honest exit (never a guessed intent), then the row
    (``honest_exit`` / per-intent card), then fail-closed honest exit for a row the validator
    should have refused at startup.
    """
    user_text = selectors.resolved_user_text(state)
    if not _intent_known(state):
        return _unknown_intent_answer(locale=locale, user_text=user_text)
    row = selectors.turn_policy(state)
    measured = selectors.resolved_worker_result(state)
    kind = selectors.resolved_task_kind(state)
    if row.budget_exhausted_writer == "honest_exit":
        return _honest_exit_answer(
            measured=measured,
            locale=locale,
            user_text=user_text,
            information_need=information_need_for(selectors.resolved_answer_source(state)),
        )
    if kind not in DETERMINISTIC_EXHAUSTION_KINDS:
        # ``validate_policy`` refuses this table at startup; if it is reached, the renderer
        # and the table disagree. Answering honestly is the only safe side of that bug.
        logger.error("answer.budget_exhausted_unmapped", task_kind=kind)
        return _honest_exit_answer(
            measured=measured,
            locale=locale,
            user_text=user_text,
            information_need=information_need_for(selectors.resolved_answer_source(state)),
        )
    return _TerminalAnswer(
        blocks=tuple(_card_blocks(kind, state=state, locale=locale, user_text=user_text, profile=profile)),
        status="success",
        confidence=TEMPLATE_CONFIDENCE,
    )


def _intent_known(state: AgentGraphState) -> bool:
    """Did this turn ever learn what was asked? Absence is a fact, not a fallback label.

    ``ContinuityPolicy.resolve(raw_intent=None)`` falls back to ``clarification_needed``.
    That default is right for a pipeline that *already passed* classification, but at the
    exhaustion boundary it would invent an intent: a turn refused on its very first request
    would render a clarification card the user never asked for (defect ②).
    """
    return selectors.classified_task_kind(state) is not None or selectors.routing_intent(state) is not None


def _unknown_intent_answer(*, locale: str, user_text: str) -> _TerminalAnswer:
    """Exhaustion before classification: say so, name the gap, never guess (defect ②)."""
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ParagraphBlock

    blocks: list[ContentBlock] = []
    line = localized_message(locale, "budget_exhausted_intent_unknown", user_text=user_text)
    if line:
        blocks.append(ParagraphBlock(type="paragraph", text=line))
    missing = localized_message(locale, "budget_exhausted_missing", user_text=user_text)
    item = localized_message(locale, "budget_exhausted_missing_intent", user_text=user_text)
    if missing and item:
        blocks.append(ParagraphBlock(type="paragraph", text=missing.format(items=item)))
    return _TerminalAnswer(
        blocks=tuple(blocks),
        status="partial",
        confidence=answer_confidence(None, _coverage_weights()),
    )


#: ``snake_case`` job code or ``key=value`` token: an internal reason, never a sentence.
_MACHINE_MISSING = re.compile(r"^(?:[a-z0-9]+_)+[a-z0-9]+$|^[a-z]+=")


def _human_missing_items(items: tuple[str, ...]) -> tuple[str, ...]:
    """The measured gaps a person can read — machine codes are dropped, not printed.

    ``WorkerResult.missing`` is a mixed tuple: human field labels («Сумма»), rendered
    placeables (``fields=Сумма``) and job codes (``evidence_quotes_not_verbatim``,
    ``chunks=all_read``). The last two are bookkeeping (P7-1E): a code with no catalog
    sentence is silence, not prose inside the answer.
    """
    return tuple(item for item in items if item.strip() and _MACHINE_MISSING.match(item.strip()) is None)


def _honest_exit_answer(
    *,
    measured: WorkerResult | None,
    locale: str,
    user_text: str,
    information_need: InformationNeed,
) -> _TerminalAnswer:
    """Proven findings + what was missing; confidence is the measurement, not a literal.

    ``information_need`` is the resolved source decision (P7-A4): a turn that needs no
    source paints no coverage — the measurement would describe a read the ask never
    asked for.
    """
    from palatium_ai.application.agents.formatter.coverage_lines import coverage_read_line
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ParagraphBlock

    blocks: list[ContentBlock] = []
    line = localized_message(locale, "budget_exhausted_honest_exit", user_text=user_text)
    if line:
        blocks.append(ParagraphBlock(type="paragraph", text=line))
    if measured is not None and measured.findings and information_need != "none":
        # One measured axis (owner decision 2026-11-21): page coverage when the reader
        # measured pages. The evidence ratio («N of M») is bookkeeping and is never
        # painted into a person's answer (P7-1E).
        covered = coverage_read_line(
            measured.coverage,
            locale=locale,
            user_text=user_text,
            read_complete=measured.read_complete,
        )
        if covered:
            blocks.append(ParagraphBlock(type="paragraph", text=covered))
    human_missing = _human_missing_items(measured.missing) if measured is not None else ()
    if human_missing:
        missing = localized_message(locale, "budget_exhausted_missing", user_text=user_text)
        if missing:
            blocks.append(
                ParagraphBlock(
                    type="paragraph",
                    text=missing.format(items="; ".join(human_missing[:5])),
                )
            )
    return _TerminalAnswer(
        blocks=tuple(blocks),
        status="partial",
        # Defect ③: five proven findings with 0.6 coverage are not a 0.0 answer. The zero
        # exists in the domain rule (no findings / no measurement), not as a literal here.
        confidence=answer_confidence(measured.coverage if measured is not None else None, _coverage_weights()),
    )


def _coverage_weights() -> CoverageWeights:
    """Confidence weights from the shipped table (SPEC-001 §5) — one accessor, not two."""
    from palatium_ai.application.orchestration import policy

    return policy.coverage_weights()


def _card_blocks(
    kind: TaskKind,
    *,
    state: AgentGraphState,
    locale: str,
    user_text: str,
    profile: ProfileProjection | None,
) -> list[ContentBlock]:
    """The deterministic card for one of the three worker-less rows (defect ①).

    Social is absent on purpose (ADR 0020): exhausted social turns never reach here —
    ``budget_exhausted_writer: honest_exit`` owns them.
    """
    if kind == "identity_question":
        from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy

        correction = _correction_signal(state)
        routing = selectors.routing_intent(state)
        captured = selectors.resolved_profile_slot_answer(state)
        identity_ask_axis: str | None
        if captured.get("slot"):
            identity_ask_axis = IdentityAskPolicy.axis_for_slot(captured["slot"])
        elif routing is not None:
            identity_ask_axis = routing.identity_ask_axis
        else:
            identity_ask_axis = None
        return _identity_blocks(
            locale=locale,
            profile=profile,
            correction=correction,
            formality=selectors.resolved_address_formality(state),
            identity_ask_axis=identity_ask_axis,
            session_org_id=(state.get("org_id") or "").strip() or None,
        )
    if kind == "capability_discovery":
        return _capability_blocks(locale=locale, user_text=user_text)
    if kind == "clarification_needed":
        return _clarification_blocks(state=state, locale=locale, user_text=user_text)
    return []


def _correction_signal(state: AgentGraphState) -> CorrectionSignal | None:
    """The dialog's structural correction, if any (one detector: ``DialogCorrectionPolicy``)."""
    from palatium_ai.domain.memory.turns import DialogTurnWindow
    from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy

    window = state.get("dialog_window")
    if not isinstance(window, DialogTurnWindow) or not window.turns:
        return None
    return DialogCorrectionPolicy.detect_correction(window.turns)


def _identity_blocks(
    *,
    locale: str,
    profile: ProfileProjection | None,
    correction: CorrectionSignal | None = None,
    formality: AddressFormality = "unset",
    identity_ask_axis: str | None = None,
    session_org_id: str | None = None,
) -> list[ContentBlock]:
    """«Как меня зовут?» is answered from facts, not with a greeting (I8).

    ``correction`` is the same structural signal the graph redacts superseded claims
    with; when present and a verified name exists, the answer acknowledges the fix
    instead of pretending nothing was replaced (C5).
    """
    from palatium_ai.application.services.identity_reply import render_identity_answer
    from palatium_ai.domain.content.content_document import ParagraphBlock

    text = render_identity_answer(
        profile,
        locale=locale,
        correction=correction,
        formality=formality,
        identity_ask_axis=identity_ask_axis,
        session_org_id=session_org_id,
    )
    return [ParagraphBlock(type="paragraph", text=text)] if text else []


def _capability_blocks(*, locale: str, user_text: str) -> list[ContentBlock]:
    """A capability card: what the assistant does, in the shipped product's own words."""
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ListBlock, ListItem, ParagraphBlock

    intro = localized_message(locale, "budget_exhausted_capability_intro", user_text=user_text)
    items = tuple(
        ListItem(text=text)
        for key in _CAPABILITY_CARD_KEYS
        for text in (localized_message(locale, key, user_text=user_text),)
        if text
    )
    if not intro or not items:
        return []
    return [ParagraphBlock(type="paragraph", text=intro), ListBlock(style="unordered", items=items)]


def _clarification_blocks(*, state: AgentGraphState, locale: str, user_text: str) -> list[ContentBlock]:
    """The turn asked for a clarification, so the card is the question — data, not a template.

    The question is either the worker's own sentence or the copy for the reason it named
    (``clarification_source_required``), resolved once by ``clarification_line``. No fallback
    beyond that: if the turn carries neither, there is nothing to render (a budget line here
    would claim an exhaustion that did not happen, and «?» would ask the user nothing). The
    caller fails closed instead of painting a card (I7).
    """
    from palatium_ai.application.agents.formatter.messages import clarification_line

    question = clarification_line(
        locale,
        question=str(state.get("clarification_question") or ""),
        reason=str(state.get("clarification_reason") or ""),
        user_text=user_text,
    )
    if not question:
        return []
    from palatium_ai.domain.content.content_document import ParagraphBlock

    return [ParagraphBlock(type="paragraph", text=question[:8000])]


#: Closed list of the capability card rows. Each one is shipped behaviour, not a promise:
#: documents (attachment pipeline), corporate search (MCP/EDMS), durable facts (memory),
#: clarification (``clarification_needed``). A new capability adds a key, not a sentence.
_CAPABILITY_CARD_KEYS: tuple[str, ...] = (
    "budget_exhausted_capability_documents",
    "budget_exhausted_capability_search",
    "budget_exhausted_capability_memory",
    "budget_exhausted_capability_clarify",
)
