# src/palatium_ai/domain/agents/formatter.py

"""Контракты агента Formatter."""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import TaskResult
from palatium_ai.domain.agents.evidence import MissingScope, WorkerResult
from palatium_ai.domain.content import ActionKind, AssumptionBasis, ContentDocument, ProvenanceState
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.domain.memory import DialogTurnWindow
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.policies.phatic import PhaticOpeningKind
from palatium_ai.domain.policies.types import (
    TRANSFORMATION_DEFAULT,
    ResolvedUncertaintyDisposition,
    TransformationKind,
)
from palatium_ai.domain.turn.state import TurnState

# Canonical structured answer (no markdown fallback field).
FormatterOutput = ContentDocument

# Stable failure code when LLM output cannot be validated as ContentDocument.
FORMATTER_OUTPUT_INVALID = "formatter_output_invalid"


class FormatterInput(BaseModel):
    """Вход Formatter агента."""

    model_config = {"frozen": True}

    task_id: str
    context_packet: ContextPacket
    worker_summary: str | None = None
    #: Measured worker record (SPEC-001 §5). ``None`` = "not measured", never "zero
    #: findings": a template/format turn has no worker, a refusal has ``missing[]``.
    #: The grounded renderer and the shape gate read this, not the self-reported prose.
    worker_result: WorkerResult | None = None
    #: Reasons the worker could not assert a complete answer even when the measured
    #: record is absent (e.g. an unmeasured refusal path). Never invented by the Formatter.
    worker_missing: tuple[str, ...] = ()
    #: What ``worker_missing`` covers (``MissingScope``). The renderer must not print
    #: «в документе не указано» unless the measured scope says the body was read in full.
    worker_missing_scope: MissingScope = "coverage"
    critic_summary: str | None = None
    requires_review: bool = False
    requires_user_choice: bool = False
    underspecification_kind: str = "none"
    revision_feedback: str | None = Field(default=None, max_length=4_000)
    # BCP-47 pin from ReplyLocalePolicy — source of truth for document.locale + prose language.
    response_locale: str = Field(default="und", min_length=2, max_length=16)
    dialog_window: DialogTurnWindow | None = None
    #: Thread fact for a phatic turn: ``opening`` = no assistant answer exists yet,
    #: ``prior`` = the thread is already open. A greeting is licensed only by
    #: ``opening``; ``None`` means the caller did not supply the fact (never a guess).
    phatic_opening: PhaticOpeningKind | None = None
    #: Contextualizer/Continuity: this ask depends on prior dialog (anaphora, a
    #: continuation, an ask about the thread). A prior-bound spoken turn reads the dialog
    #: as whole turns instead of the single open-thread fact.
    refers_to_prior: bool = False
    #: Thread fact (seam 3d, owner step 4): the thread already carries attachments.
    #: The user-facing boundary may not claim «файлы не прикреплены» while true (I7).
    has_thread_files: bool = False
    #: Verbatim user ask before Contextualizer enrichment. When non-empty, the writer
    #: prompt uses this as ``user_text``; ``context_packet.user_text`` remains the
    #: rewritten retrieval/routing query (I23 / ADR 0028).
    raw_user_text: str = Field(default="", max_length=8_000)
    memory_hints: tuple[str, ...] = ()
    # Kinds aligned 1:1 with ``memory_hints`` (060 MemoryType); empty = unknown.
    # Personalisation needs the kind: a pinned ask («сравни файлы») is not a preference.
    memory_hint_kinds: tuple[str, ...] = ()
    #: Заметки пользователя этого треда (scratchpad-пины, D4b-2). Отдельный канал, а не
    #: строка в ``memory_hints``: пин — прямая просьба, факт памяти — справочная находка.
    #: Одна строка не бывает в обоих каналах (иначе заметка дублируется в промпте).
    recent_notes: tuple[str, ...] = ()
    # How a format-continuation transforms prior (none/restructure/expand/shorten/rewrite).
    # A content transform is answered from ``prior_context``/worker text, never the thread.
    transformation: TransformationKind = TRANSFORMATION_DEFAULT
    # Continuity-trusted prior answer being transformed (presentation fallback source).
    prior_context: str | None = None
    # False when this turn is under the single-writer contract and the Formatter is
    # the owner: painting the worker draft first would be replaced by the Formatter's
    # own composition (055). Legacy turns keep the early-prose fallback.
    allow_worker_fallback: bool = True
    # Worker summary is a deterministic policy refusal (file unresolved / empty
    # grounding). Formatter must not LLM-rewrite it (W10 P0.3 EN upload ask).
    policy_refusal: bool = False
    #: §4 resolved disposition (from Intent/packet). ``default_with_mark`` is rendered as a
    #: boundary notice (ADR 0023), so it must survive verbosity_budget=minimal.
    uncertainty_disposition: ResolvedUncertaintyDisposition | None = None
    uncertainty_reason: str = Field(default="", max_length=128)
    #: Closed reason *code* for the assumption axis (ADR 0023). Typed, server-assigned:
    #: the renderer maps it to a catalog line, so the model never authors the explanation
    #: any more than it authors the guarantee. ``None`` when the turn has no assumption or
    #: the code is outside ``AssumptionBasis`` (fail closed on the explanation only).
    assumption_basis: AssumptionBasis | None = None
    #: Профиль пользователя для блока ``KNOWN FACTS`` (SPEC-005, I8). Читается
    #: ``memory_recall.load_profile`` — детерминированно, без векторного поиска; пустой
    #: кортеж означает «сказать нечего», а не «пользователь неизвестен».
    profile_facts: tuple[ProfileFact, ...] = ()
    #: Состояние хода для блока ``ACTIVE DOCUMENT`` (SPEC-002). ``None`` — документ хода не
    #: измерен; форматер тогда не рисует блок, а не угадывает файл.
    turn_state: TurnState | None = None
    #: Server-assigned provenance of this turn (ADR 0022). ``unverified`` = the worker
    #: answered without retrieval hits; ``not_applicable`` = no check applied (greeting,
    #: identity, social, refusal). The value is *data*, not copy: the document boundary
    #: renders the localized notice, so the model's input never carries a banner it could
    #: drop, reword or expand into an essay.
    provenance: ProvenanceState = "not_applicable"


class FormatterTaskResult(TaskResult):
    """TaskResult с ContentDocument и серверными HITL-карточками."""

    output: ContentDocument | None = None
    hitl_cards: tuple[HITLCardView, ...] = Field(default_factory=tuple)


#: Review verbs a turn may offer when the server already asked for a review.
#: ``dismiss`` closes a card without a decision, so it is not a review verb here.
_REVIEW_ACTION_KINDS: frozenset[ActionKind] = frozenset({"confirm", "approve", "reject"})
#: Option cards: ``<hitl-choice>`` and ``<hitl-action kind="custom">`` both land here.
_CHOICE_ACTION_KINDS: frozenset[ActionKind] = frozenset({"custom"})


def expected_action_kinds(task_input: FormatterInput) -> frozenset[ActionKind]:
    """Server-owned allowlist of HITL actions for one turn (S-03, 020).

    ``<hitl-action>`` is model-authored text, so without a gate any document pasted
    into the prompt could mint an "Approve" button that the user then trusts. The
    turn has to ask for a decision first: ``requires_review`` buys the review verbs,
    and ``requires_user_choice``/``discrete_choice`` buys option cards. Every other
    turn expects no action, so a tag is dropped as data instead of rendered.
    """
    kinds: set[ActionKind] = set()
    if task_input.requires_review:
        kinds |= _REVIEW_ACTION_KINDS
    if task_input.requires_user_choice or task_input.underspecification_kind == "discrete_choice":
        kinds |= _CHOICE_ACTION_KINDS
    return frozenset(kinds)
