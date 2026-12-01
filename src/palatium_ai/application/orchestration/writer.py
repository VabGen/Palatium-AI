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
from palatium_ai.domain.policies.presentation import (
    PresentationOwnershipDecision,
    PresentationOwnershipPolicy,
)
from palatium_ai.domain.policies.types import PRESENTATION_OWNER_DEFAULT

if TYPE_CHECKING:
    from palatium_ai.domain.content.content_document import ContentBlock, ContentDocument
    from palatium_ai.domain.memory.profile_facts import ProfileProjection
    from palatium_ai.domain.policies.dialog_correction import CorrectionSignal
    from palatium_ai.domain.policies.phatic import PhaticOpening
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
    """True when a *budget-exhausted* social turn's answer is our shipped template.

    Live social turns are composed by the writer: the greeting, «как дела» and a question
    about the assistant's own behaviour are language, and language belongs to the model
    with ``KNOWN FACTS``/``ADDRESS FORMALITY`` in context (ADR 0020). The template remains
    only where the turn ran out of calls — the row says ``budget_exhausted_writer:
    deterministic``, so the greeting is the answer the turn still owes.

    One predicate, two callers — the repeat fuse decides *whether a repeat is a fault* with
    it, and the exhaustion renderer reads the same row. It must therefore be gated on the
    exhaustion flag: without it a *composed* answer would be exempted from the fuse as if it
    were our own copy, which is the opposite of what the fuse exists for.

    A social turn with material (an attachment, a worker summary, a user-choice card) stays
    composed even when exhausted; only the four worker-less rows have a template answer.
    """
    if not state.get("budget_exhausted"):
        return False
    if selectors.resolved_task_kind(state) != "social_conversation":
        return False
    if (selectors.resolved_worker_summary(state) or "").strip():
        return False
    if selectors.attachment_blocks(state):
        return False
    return not selectors.requires_user_choice(state)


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
    * ``deterministic`` — only the four rows whose answer exists without any work
      (``DETERMINISTIC_EXHAUSTION_KINDS``): a greeting for social, the stored identity fact
      for «как меня зовут?», a capability card, a clarification card. One greeting for all
      of them was the defect ① this function exists to remove;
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
    """The deterministic greeting: the budget-exhausted answer and the I20 tripwire sink.

    It is no longer how a live social turn is answered — the writer composes that answer
    (ADR 0020). Two callers remain, both terminal by design:

    * ``render_budget_exhausted`` — the row says the turn still owes this greeting when no
      model call is left (SPEC-007 §3);
    * ``nodes._gate_meta_answer`` — a model answer that leaked our plumbing is replaced by
      this copy, because the model that just wrote the report is the worst judge of it (020)
      and a second completion would spend the budget the guard exists to protect.

    A greeting has no source material, so a composing model would receive a payload of our
    own field names and nothing to answer from (live 2026-11-20: «Ситуация / РЕКОМЕНДАЦИИ»
    on ``<formatter_input>``). The template has a verified name at most, so no invented fact
    is possible.

    Same renderer as the budget-exhausted greeting (one owner, I11): the greeting a turn
    owes must not change with whether a model happened to be available.
    """
    from palatium_ai.application.agents.formatter.answer_delta import emit_content_document

    locale = selectors.resolved_response_locale(state)
    user_text = selectors.resolved_user_text(state)
    blocks = tuple(
        _greeting_blocks(
            locale=locale,
            user_text=user_text,
            profile=profile,
            formality=_social_formality(state, user_text=user_text),
            opening=_phatic_opening(state, locale=locale, user_text=user_text, profile=profile),
        )
    )
    if not blocks:
        # Missing copy is a defect, not a reason to fall back to a model (I7).
        logger.error("answer.social_greeting_no_copy", locale=locale)
        return None

    document = _template_document(locale=locale, blocks=blocks, confidence=TEMPLATE_CONFIDENCE)
    emit_content_document(document)
    return FormatterTaskResult(
        task_id=selectors.require_task_id(state),
        agent_role="formatter",
        status="success",
        confidence=TEMPLATE_CONFIDENCE,
        requires_review=False,
        output=document,
    )


def _social_formality(state: AgentGraphState, *, user_text: str) -> AddressFormality:
    """Which register the template answers in — the user's, not a formal default.

    2026-11-30 live: «привет» was answered «Здравствуйте! Я на связи.». ``TurnState``
    records only *evidence* (second-person pronouns), and a greeting carries none, so
    ``unset`` fell through to the catalog's ``*[formal]`` variant. A greeting that
    mirrors the user is not a claim about them, so the turn's own wording is the nearest
    evidence there is, and ``informal`` is the safe default when it proves nothing.

    ``formal`` stays sticky when the turn state proved it: a user who wrote «вы» must
    not be answered with «ты» just because one message happened to carry no pronoun.
    """
    from palatium_ai.domain.policies.address_formality import AddressFormalityPolicy

    resolved = selectors.resolved_address_formality(state)
    if resolved != "unset":
        return resolved
    return AddressFormalityPolicy.detect(user_text) or "informal"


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
        return _honest_exit_answer(measured=measured, locale=locale, user_text=user_text)
    if kind not in DETERMINISTIC_EXHAUSTION_KINDS:
        # ``validate_policy`` refuses this table at startup; if it is reached, the renderer
        # and the table disagree. Answering honestly is the only safe side of that bug.
        logger.error("answer.budget_exhausted_unmapped", task_kind=kind)
        return _honest_exit_answer(measured=measured, locale=locale, user_text=user_text)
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


def _honest_exit_answer(
    *,
    measured: WorkerResult | None,
    locale: str,
    user_text: str,
) -> _TerminalAnswer:
    """Proven findings + what was missing; confidence is the measurement, not a literal."""
    from palatium_ai.application.agents.formatter.coverage_lines import (
        coverage_evidence_line,
        coverage_read_line,
    )
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ParagraphBlock

    blocks: list[ContentBlock] = []
    line = localized_message(locale, "budget_exhausted_honest_exit", user_text=user_text)
    if line:
        blocks.append(ParagraphBlock(type="paragraph", text=line))
    if measured is not None and measured.findings:
        # Two measured axes, two lines (owner decision 2026-11-21): a single "N из M" line
        # used to print ``units_read`` as the denominator when the size was unknown.
        blocks.extend(
            ParagraphBlock(type="paragraph", text=covered)
            for covered in (
                coverage_read_line(measured.coverage, locale=locale, user_text=user_text),
                coverage_evidence_line(measured.coverage, locale=locale, user_text=user_text),
            )
            if covered
        )
    if measured is not None and measured.missing:
        missing = localized_message(locale, "budget_exhausted_missing", user_text=user_text)
        if missing:
            blocks.append(
                ParagraphBlock(
                    type="paragraph",
                    text=missing.format(items="; ".join(measured.missing[:5])),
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
    """The deterministic card for one of the four worker-less rows (defect ①)."""
    if kind == "social_conversation":
        return _greeting_blocks(
            locale=locale,
            user_text=user_text,
            profile=profile,
            formality=selectors.resolved_address_formality(state),
            opening=_phatic_opening(state, locale=locale, user_text=user_text, profile=profile),
        )
    if kind == "identity_question":
        correction = _correction_signal(state)
        return _identity_blocks(
            locale=locale,
            profile=profile,
            correction=correction,
            formality=selectors.resolved_address_formality(state),
        )
    if kind == "capability_discovery":
        return _capability_blocks(locale=locale, user_text=user_text)
    if kind == "clarification_needed":
        return _clarification_blocks(state=state, locale=locale, user_text=user_text)
    return []


def _phatic_opening(
    state: AgentGraphState,
    *,
    locale: str,
    user_text: str,
    profile: ProfileProjection | None,
) -> PhaticOpening:
    """Decide whether this social turn opens with the greeting, and why not.

    The domain policy takes *state* signals only: the thread's earlier answers, the user's own
    claim that the greeting happened, and a restatement of the verified name. The writer adds
    the one thing the domain does not hold — the shipped greeting wording, so "has this thread
    greeted?" is compared against our own copy rather than against user phrases — and forwards
    the turn's ``phatic_opening`` fact, which outranks that comparison: a model-composed
    greeting opened the thread just as much as ours.
    """
    from palatium_ai.application.i18n import catalog_templates
    from palatium_ai.domain.policies.phatic import decide_greeting

    window = state.get("dialog_window")
    prior = window.assistant_contents() if window is not None else ()
    templates = tuple(
        text
        for lang in ("ru", "en")
        for key in ("budget_exhausted_greeting", "budget_exhausted_greeting_named")
        for text in catalog_templates(lang, key, user_text=user_text)
    )
    _ = locale  # the greeting may have been rendered in the previous turn's locale
    return decide_greeting(
        user_text=user_text,
        prior_assistant_texts=prior,
        verified_name=profile.usable_name if profile is not None else None,
        unconfirmed_name=profile.unverified_name if profile is not None else None,
        templates=templates,
        # State, not wording: a greeting the model composed is invisible to the template
        # comparison above, but it still opened the thread.
        phatic_opening=state.get("phatic_opening"),
    )


def _greeting_blocks(
    *,
    locale: str,
    user_text: str,
    profile: ProfileProjection | None,
    formality: AddressFormality,
    opening: PhaticOpening,
) -> list[ContentBlock]:
    """A greeting stays a greeting — with the verified name only, never an invented one.

    Every non-greeting outcome is a *typed* reason rendered by shipped copy, never a new
    sentence and never a variation list (owner hypotheses X4/S2b):

    * ``repeats_known_name`` — the user restated the verified name; acknowledge the fact
      (identity renderer, same owner as «Тебя зовут …»);
    * ``repeats_unconfirmed_name`` — the same restatement against an inferred name; ask the
      shipped confirmation question, which ``SlotAnswerPolicy`` can capture (ADR 0008);
    * ``prior_greeting`` / ``claimed_prior_greeting`` — the thread already opened; answer with
      the phatic continuation line. It used to paint the capability card, which answered
      «как у тебя дела» with «Могу помочь так:» (live defect 2026-11-23): a capability card is
      the answer to «что ты умеешь?» (``capability_discovery``), not to small talk.
    """
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ParagraphBlock
    from palatium_ai.domain.policies.phatic import REPEATS_KNOWN_NAME, REPEATS_UNCONFIRMED_NAME

    if opening.reason == REPEATS_KNOWN_NAME:
        from palatium_ai.application.services.identity_reply import render_name_restated

        text = render_name_restated(profile, locale=locale, formality=formality)
        return [ParagraphBlock(type="paragraph", text=text)] if text else []
    if opening.reason == REPEATS_UNCONFIRMED_NAME:
        return _identity_blocks(locale=locale, profile=profile, formality=formality)
    if not opening.greet:
        return _continuation_blocks(locale=locale, user_text=user_text)
    name = profile.usable_name if profile is not None else None
    key = "budget_exhausted_greeting_named" if name else "budget_exhausted_greeting"
    greeting = localized_message(locale, key, user_text=user_text, formality=formality)
    return [ParagraphBlock(type="paragraph", text=greeting.format(name=name or ""))] if greeting else []


def _continuation_blocks(*, locale: str, user_text: str) -> list[ContentBlock]:
    """A phatic line for a thread past its opening — never a capability dump (I20).

    One sentence keeps the sibling of the greeting: it does not re-greet, does not claim a
    feeling, and does not answer a question the user did not ask. Capability rows stay where
    they belong — ``capability_discovery`` renders ``_capability_blocks``.
    """
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import ParagraphBlock

    line = localized_message(locale, "social_continuation", user_text=user_text)
    return [ParagraphBlock(type="paragraph", text=line)] if line else []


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
) -> list[ContentBlock]:
    """«Как меня зовут?» is answered from facts, not with a greeting (I8).

    ``correction`` is the same structural signal the graph redacts superseded claims
    with; when present and a verified name exists, the answer acknowledges the fix
    instead of pretending nothing was replaced (C5).
    """
    from palatium_ai.application.services.identity_reply import render_identity_answer
    from palatium_ai.domain.content.content_document import ParagraphBlock

    text = render_identity_answer(profile, locale=locale, correction=correction, formality=formality)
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
