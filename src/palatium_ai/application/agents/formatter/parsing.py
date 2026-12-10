# src/palatium_ai/application/agents/formatter/parsing.py

"""Parse/align Formatter JSON; build minimal cache-friendly user payload (065)."""

from __future__ import annotations

import json
import math

from dataclasses import dataclass
from typing import cast

from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
from palatium_ai.application.agents.formatter.config import (
    FORMATTER_ATTACHMENT_MAX_CHARS,
    FORMATTER_DIALOG_MAX_TOKENS,
    FORMATTER_SOCIAL_PRIOR_ACK_MAX_CHARS,
    FORMATTER_SOCIAL_PRIOR_MAX_CHARS,
    FORMATTER_SOURCE_MAX_CHARS,
    MIN_PIPELINE_CONFIDENCE,
    REVIEW_CONFIDENCE_CAP,
    FormatterStyleHint,
)
from palatium_ai.application.agents.formatter.icon_sanitizer import (
    coerce_icon_fields,
    strip_hitl_document_payload,
)
from palatium_ai.application.services.turn_context import TurnContext
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.evidence import MissingScope, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput, expected_action_kinds
from palatium_ai.domain.content import AssumptionBasis, ContentDocument, ProvenanceState
from palatium_ai.domain.content.markdown_blocks import plain_paragraph_count
from palatium_ai.domain.dialog.history import history_messages, limit_history_with_compaction
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.llm.json_codec import JSONCodec
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.llm.response_parser import parse_llm_payload
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.memory.recent_notes import classify_recent_notes
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.dialog_correction import DialogCorrectionPolicy
from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.phatic import PhaticOpeningKind
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts
from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import (
    CONTENT_GENERATION_CAPABILITY,
    DOCUMENT_GENERATION_CAPABILITY,
    SUBSTANTIVE_USER_PAYLOAD_CHARS,
    ResolvedUncertaintyDisposition,
)
from palatium_ai.domain.policies.untrusted_content import (
    budget_untrusted_text,
    count_fence_blocks,
)
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy
from palatium_ai.domain.policies.verbosity import VerbosityPolicy
from palatium_ai.domain.turn.state import TurnState

logger = get_logger(__name__)

#: Markers that prove the worker body is an incomplete dump / edge clip — never
#: paint as ``plain_text`` (live OCR appendix dumps with ``[worker truncated N]``).
_INCOMPLETE_DUMP_MARKERS: tuple[str, ...] = (
    "[attachment extraction truncated]",
    "[attachment body truncated]",
    "[attachment context truncated",
    "[file text truncated",
    "[worker truncated",
    "[mcp truncated",
)


def _log_document_repair(repair: str, head: str) -> None:
    """Telemetry for a decoded model JSON: the strategy, never the prose (020)."""
    _ = head
    logger.warning("formatter.document_json.repaired", repair=repair)


#: One decoder for every JSON-shaped Formatter answer: fences/prose are extracted,
#: deterministic repairs run before the heuristic one (``json_repair``).
_DOCUMENT_CODEC = JSONCodec(on_repair=_log_document_repair)


def parse_formatter_document(raw_content: str) -> ContentDocument:
    """Извлекает JSON и валидирует как ContentDocument.

    One contract for every JSON-shaped model answer (``schema_first`` streaming and
    the legacy Markdown path): fences/prose/trailing commas are handled by the codec,
    a missing ``meta`` gets the documented defaults, and layout values the UI registry
    cannot render (unknown icon names) are dropped instead of failing the document.
    """
    payload, dropped_icons = coerce_icon_fields(_DOCUMENT_CODEC.loads(raw_content))
    if dropped_icons:
        logger.warning("formatter.icons.dropped", count=dropped_icons)
    from palatium_ai.application.agents.formatter.layout_coercion import coerce_layout_fields

    payload, layout_fixes = coerce_layout_fields(payload)
    if layout_fixes:
        logger.info("formatter.layout.coerced", count=layout_fixes)
    # Two boundaries, one rule (S4/V1): the markdown parser strips ``<hitl-*>`` before it
    # blockifies, the deterministic builder does the same for 0-LLM drafts — and the
    # schema-first contract carries ``actions[]`` in its own field, so nothing removed a
    # tag the model still wrote into a paragraph. The tag is our notation, never answer
    # text; ``code``/``formula`` bodies are exempt inside the walker (they are data).
    if isinstance(payload, dict):
        payload, stripped_markup = strip_hitl_document_payload(payload)
        if stripped_markup:
            logger.warning("formatter.hitl.markup_stripped", surface="document")
    return parse_llm_payload(
        payload,
        ContentDocument,
        default_factory={
            "meta": {
                "confidence": 0.7,
                "requires_review": False,
                "source_refs": [],
                "interaction": "none",
            }
        },
    )


def gate_document_actions(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """Drop model-authored actions the turn's server policy did not ask for (S-03).

    ``schema_first`` carries ``actions`` as document JSON, so a document pasted into
    the prompt could claim an "Approve" button just as a Markdown tag could. The
    allowlist is the same policy call as the tag gate, and a ``confirm`` frame that
    lost its only action falls back to ``"none"`` instead of rendering an empty row.
    """
    if not document.actions:
        return document
    allowed = expected_action_kinds(task_input)
    kept = tuple(action for action in document.actions if action.kind in allowed)
    if len(kept) == len(document.actions):
        return document
    for action in document.actions:
        if action.kind not in allowed:
            agent_metrics.record_hitl_tag_dropped(kind=action.kind)
    logger.warning(
        "formatter.hitl.action_dropped",
        dropped=len(document.actions) - len(kept),
        task_id=str(task_input.task_id),
    )
    meta = document.meta
    if not kept and meta.interaction != "none":
        meta = meta.model_copy(update={"interaction": "none"})
    return document.model_copy(update={"actions": kept, "meta": meta})


def _strip_hitl_document_markup(document: ContentDocument) -> tuple[ContentDocument, int]:
    """Remove ``<hitl-*>`` from a finished document; ``0`` means it was already clean.

    Thin alias over the domain walk: the Formatter boundary and the publish boundary
    must not be two ideas of where a tag ends (050 / C14).
    """
    from palatium_ai.domain.policies.hitl_markup import clean_document

    return clean_document(document)


def _strip_social_reply_title(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """Drop document chrome a spoken reply never needed (live 2026-11-30 / 2026-12-01).

    A spoken social turn answers a *line*, so a ``title`` is typed-contract residue, not
    the user's answer. Stripped here on every Formatter path so ``MetaAnswerPolicy`` does
    not see chrome and the preview/``result`` stay the same text (040). Applies when the
    style is ``social_reply`` *or* the kind is ``social_conversation`` — a mis-wired style
    hint must not leave the title for the tripwire.
    """
    if not document.title:
        return document
    kind = task_input.context_packet.task_kind.strip()
    if resolve_style_hint(task_input) != "social_reply" and kind != "social_conversation":
        return document
    logger.info(
        "formatter.social_reply.title_dropped",
        title_len=len(document.title.strip()),
        surface="aligned",
        task_kind=kind or None,
    )
    return document.model_copy(update={"title": None})


def align_formatter_meta(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """Синхронизирует meta/locale с пайплайном (locale pin — source of truth)."""
    from palatium_ai.application.services.turn_link_allowlist import (
        get_turn_link_allowlist,
        get_turn_link_prose_mode,
    )
    from palatium_ai.domain.attachments.citations import sanitize_source_refs
    from palatium_ai.domain.content.citations.markers import strip_citation_markers
    from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy
    from palatium_ai.domain.policies.link_safety import LinkSafetyPolicy

    # Last user-facing boundary of every Formatter path (LLM, fast path, deterministic
    # fallback): internal contract vocabulary the model mirrored from our payload/prompts
    # must not reach blocks, card labels or the persisted transcript (020, 055).
    document = InternalVocabularyPolicy.sanitize_document(document)
    # Seam 3c/3d (owner step 4): a tool payload dump (raw JSON, ``document_id``, ``stub``)
    # is not answer text, and «файлы не прикреплены» is not assertable while the thread
    # carries files (I7). Same boundary as the vocabulary scrub so the LLM path, the fast
    # path and ``grounded_render`` cannot drift apart.
    from palatium_ai.domain.policies.answer_prose_boundary import (
        AttachmentPresencePolicy,
        ToolPayloadLeakPolicy,
    )

    document = ToolPayloadLeakPolicy.sanitize_document(document)
    document = AttachmentPresencePolicy.sanitize_document(
        document,
        has_thread_files=task_input.has_thread_files,
    )
    # G14: a contact value (phone, email, extension) is shown only when this turn's own
    # words asked for it. The self-card carries all three for every employee; printing
    # them in an answer to «кто я» is disclosure nobody requested. Same boundary as the
    # vocabulary scrub, so fast path, worker writer and the LLM path cannot drift apart.
    from palatium_ai.domain.policies.contact_disclosure import ContactDisclosurePolicy

    asked_for_contacts = ContactDisclosurePolicy.asks_for_contacts(
        task_input.raw_user_text or task_input.context_packet.user_text
    )
    document = ContactDisclosurePolicy.sanitize_document(document, asked=asked_for_contacts)
    # V1/S4 rides the same boundary: ``<hitl-*>`` is our notation, never answer text. The
    # parsers strip it in the payload they build, but a document that never sees a parser
    # — ``grounded_render`` projects a worker ``Finding.claim`` verbatim — carried the raw
    # tag into ``block_delta`` and ``result``: the user reads our grammar and the client
    # hides it only on the markdown preview path, so the two carriers disagreed. The walk
    # is the one ``parse_formatter_document`` already uses, applied to the finished
    # document instead of the raw payload (050: one rule, no second copy).
    document, hitl_stripped = _strip_hitl_document_markup(document)
    if hitl_stripped:
        logger.warning("formatter.hitl.markup_stripped", surface="aligned")
    # V2/D1: a link, image or bare URL is content only when this turn's own inputs
    # spelled it out (user words / attachment fences / previous answer). Runs at the
    # same boundary as the vocabulary scrub, so fast path, worker writer, grounded
    # render and the LLM path cannot drift apart. The mode is the turn's, read here
    # rather than defaulted per call: a preview that enforced while the document
    # observed would repaint the answer on ``result`` (040).
    document, link_events = LinkSafetyPolicy.sanitize_document(
        document,
        get_turn_link_allowlist(),
        prose_mode=get_turn_link_prose_mode(),
    )
    for event in link_events:
        agent_metrics.record_urls_stripped(
            reason=event.reason,
            surface="document",
            outcome=event.outcome,
        )
    document = gate_document_actions(document, task_input)
    from palatium_ai.domain.policies.motive_attribution import MotiveAttributionPolicy

    motive_edit = MotiveAttributionPolicy.strip(document)
    if motive_edit.changed:
        # C6: a fabricated motive ("я просто не хочу быть навязчивым") is not a fact
        # about the turn. The sentence is removed here — the same boundary where the
        # false «current session» frame is rewritten — so no prompt request is the
        # only thing standing between the model and the user (020, I10).
        document = motive_edit.document
        agent_metrics.record_motive_attribution(outcome="emptied" if motive_edit.emptied_blocks else "stripped")
        logger.warning(
            "formatter.motive_attribution.stripped",
            sentences=motive_edit.stripped_sentences,
            emptied_blocks=motive_edit.emptied_blocks,
            blocks=list(motive_edit.changed_blocks),
        )
    from palatium_ai.domain.content.content_document import normalize_document_list_nesting
    from palatium_ai.domain.policies.presentation_icons import PresentationIconPolicy
    from palatium_ai.domain.policies.section_labels import SectionLabelsPolicy

    # Authored labels inside one paragraph are sections, not prose (comparison takeaway
    # + recommendation arrive fused as ``**Вывод:** … **Рекомендация:** …``). Runs before
    # icon chrome so the recovered lead heading gets the kind icon — and only while no
    # typed block is on screen: restructuring painted blocks would snap the answer (040).
    if not _structured_blocks_already_painted():
        document = SectionLabelsPolicy.apply(document)
    # Nesting + TokenIcon chrome — global for every shape, after vocabulary scrub.
    document = PresentationIconPolicy.enrich(normalize_document_list_nesting(document))

    # A spoken reply worn under the typed contract (``social_reply``) carries the
    # schema's ``title`` because the model fills the required shape by habit. That
    # title is what ``MetaAnswerPolicy`` tripped on, and the live defect (2026-11-30)
    # was the repair: the already-streamed answer was replaced with a template. The
    # body is the answer, the chrome is not — drop it here, on every path, so the
    # stream and the ``result`` event carry the same text (040: no repaint on finish).
    document = _strip_social_reply_title(document, task_input)

    confidence = clamp_confidence(document.meta.confidence)
    if task_input.requires_review:
        confidence = min(confidence, REVIEW_CONFIDENCE_CAP)
    elif confidence < MIN_PIPELINE_CONFIDENCE:
        confidence = MIN_PIPELINE_CONFIDENCE

    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or "und"
    has_attachments = bool((task_input.context_packet.untrusted_context or "").strip())

    interaction = document.meta.interaction
    choice_required = task_input.requires_user_choice or task_input.underspecification_kind == "discrete_choice"
    if choice_required and interaction == "none":
        interaction = "choice"
    elif has_attachments and not task_input.requires_user_choice and interaction == "choice":
        # Upload grounds the ask — drop LLM exclusive-menu tags about prior topics (055).
        interaction = "none"
    # Cite chips only from refs the document declared. Fenced uploads ground the
    # worker; auto-union stamped every Continuity-rehydrated follow-up (055).
    # Bare UUIDs / attachment:<uuid> are not user-facing — sanitize drops them.
    merged_refs = sanitize_source_refs(document.meta.source_refs)
    # Resolvable ``[n]`` stay for cite chips; dangling / zero-source markers are
    # stripped (raw ``[13]`` is not grounding). Then comparison side columns get
    # real upload basenames so users see which file is which.
    from palatium_ai.domain.content.compare_columns import apply_compare_column_filenames

    document = strip_citation_markers(document, source_count=len(merged_refs))
    document = apply_compare_column_filenames(document, filenames=merged_refs)
    # Passport label-bullets → kv first; then inventory Steps → unordered bullets/checks
    # so demoted catalogues are not re-folded into kv panels (dots stay dots).
    # Promote is idempotent with ``prepare_block_for_stream_paint`` (already on
    # ``block_delta``). Steps↔list chrome needs ``response_shape`` and must NOT run
    # after typed blocks are on screen — that swap is the stream→final format flip
    # Hybrid SSE forbids (040 / layout_shift_count == 0).
    document = _promote_label_lists_to_kv(document)
    if not _structured_blocks_already_painted():
        document = _align_list_vs_steps_chrome(document, task_input)
        document = _enforce_fragment_dump_rule(document, task_input)

    aligned = document.model_copy(
        update={
            "locale": locale,
            "meta": document.meta.model_copy(
                update={
                    "requires_review": task_input.requires_review,
                    "confidence": confidence,
                    "interaction": interaction,
                    "source_refs": merged_refs,
                    # Server-owned axis (W7): the model cannot declare its own length
                    # budget, so the pipeline value always wins over a model guess.
                    "verbosity_budget": VerbosityPolicy.for_transformation(task_input.transformation),
                }
            ),
        }
    )
    # Medium recall into a fresh thread must not be framed as dialog-window context
    # (W10.1 P0.2). Pure post-process — no prompt change.
    # Provenance and assumption are measurements, not copy (ADR 0022/0023): the turn's
    # trust state becomes localized callouts here, at the boundary every renderer passes
    # through. Doing it at the document — not in ``worker_summary`` or the draft body — is
    # what keeps the model out of the guarantee: it can neither drop, reword nor expand a
    # notice into disclaimer prose.
    from palatium_ai.application.agents.formatter.notices import TrustNotices
    from palatium_ai.domain.policies.attribution import AttributionPolicy

    trust = TrustNotices.turn_state(task_input)
    aligned = TrustNotices.apply(
        aligned,
        unverified=trust.unverified,
        provenance=trust.provenance,
        assumed=trust.assumed,
        basis=trust.basis,
        basis_unknown=trust.basis_unknown,
        user_text=trust.user_text,
        formality=trust.formality,
    )
    attributed = AttributionPolicy.rewrite_false_current_session(
        aligned,
        memory_hints=task_input.memory_hints,
    )
    # Expand repair may have already degraded the worker summary; if the writer
    # still invents, the surface gate replaces with quote-only degraded text.
    from palatium_ai.application.agents.formatter.expand_surface import enforce_expand_surface

    return enforce_expand_surface(attributed, task_input)


def clamp_confidence(value: float) -> float:
    """LLM-мусор (NaN/inf/вне диапазона) не должен проехать в UI-контракт."""
    if not math.isfinite(value):
        return 0.0
    return min(max(value, 0.0), 1.0)


def _structured_blocks_already_painted() -> bool:
    """True when at least one typed ``block_delta`` already reached the client."""
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    bridge = get_turn_sse_bridge()
    return bridge is not None and bridge.sse_first_block_recorded


def _align_list_vs_steps_chrome(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """Inventories → bullets/checks; real processes → StepsBlock (shape/kind axis).

    Under document_analysis (and auto+analysis) status-less steps are catalogues —
    demote them and do not promote emphasized ordered lists into number badges.
    Plan / process answers still promote (shared MechanicalRestructurePolicy, 050).
    """
    from palatium_ai.domain.policies.mechanical_restructure import MechanicalRestructurePolicy
    from palatium_ai.domain.policies.shape import ShapeRecipePolicy

    shape = task_input.context_packet.response_shape
    if MechanicalRestructurePolicy.inventories_use_list_markers(shape=shape, kind=document.meta.kind):
        demoted = MechanicalRestructurePolicy.demote_inventory_steps(document.blocks)
        if demoted is not None:
            document = document.model_copy(update={"blocks": demoted})
        if ShapeRecipePolicy.coerce(shape) == "inventory":
            listed = MechanicalRestructurePolicy.promote_parallel_paragraphs_to_list(document.blocks)
            if listed is not None:
                return document.model_copy(update={"blocks": listed})
        return document

    promoted = MechanicalRestructurePolicy.promote_emphasized_ordered_lists(document.blocks)
    if promoted is None:
        return document
    return document.model_copy(update={"blocks": promoted})


def _promote_label_lists_to_kv(document: ContentDocument) -> ContentDocument:
    """Unordered label/value bullets → KeyValueBlock (Kimi metadata panels)."""
    from palatium_ai.domain.policies.mechanical_restructure import MechanicalRestructurePolicy

    promoted = MechanicalRestructurePolicy.promote_label_lists_to_kv(document.blocks)
    if promoted is None:
        return document
    return document.model_copy(update={"blocks": promoted})


def _enforce_fragment_dump_rule(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """P9 §6.1: a flat fragment run is never published when no quote was asked (C1).

    The exemption is the product's own quote signal (the same seal the fence path uses),
    so a verbatim ask keeps its fragments and every other turn gets a document. Repairing
    here — one boundary every writer passes through — is what keeps the worker, the fast
    path and the LLM renderer from each growing their own dump check (I11).
    """
    from palatium_ai.domain.policies.fragment_dump import FragmentDumpPolicy
    from palatium_ai.domain.policies.shape import ShapeRecipePolicy

    repair = FragmentDumpPolicy.apply(
        document,
        quote_requested=seals_verbatim_body(task_input),
        list_requested=ShapeRecipePolicy.coerce(task_input.context_packet.response_shape) == "inventory",
    )
    if repair is None:
        return document
    agent_metrics.record_node_execution("formatter", f"emit:fragment_dump_{repair.kind}")
    logger.warning(
        "formatter.fragment_dump.repaired",
        repair=repair.kind,
        rows=repair.rows,
        task_id=str(task_input.task_id),
    )
    return repair.document


@dataclass(frozen=True)
class _PromptFlags:
    """Одно решение о содержимом промпта: пейлоад и история не могут разойтись.

    ``source`` решает, что главное в этом ходе (черновик воркера или речь пользователя),
    ``social_synthesis`` — что ответ надо сочинить. Оба признака раньше считались внутри
    ``build_formatter_user_payload``; теперь их читают и payload, и сборка истории сообщений,
    иначе «какой ход считается социальным» имел бы двух владельцев (050).
    """

    source: str
    user_text: str
    has_attachments: bool
    social_synthesis: bool
    content_transform: bool


def _prompt_flags(task_input: FormatterInput) -> _PromptFlags:
    has_attachments = bool((task_input.context_packet.untrusted_context or "").strip())
    source = _clip(
        mechanical_cleanup((task_input.worker_summary or "").strip()),
        FORMATTER_SOURCE_MAX_CHARS,
    )
    content_transform = TransformPolicy.needs_reason_over_prior(task_input.transformation)
    if content_transform and not source:
        # The target of expand/shorten/rewrite is the prior answer, never the ask:
        # a composer that receives only ``user_text`` answers the instruction instead of
        # transforming the text (055).
        source = _clip(
            mechanical_cleanup((task_input.prior_context or "").strip()),
            FORMATTER_SOURCE_MAX_CHARS,
        )
    # Writer ask is verbatim when Continuity carried ``raw_user_text``; rewritten
    # ``context_packet.user_text`` stays the retrieval/routing query (I23 / ADR 0028).
    raw_ask = (task_input.raw_user_text or "").strip()
    packet_ask = (task_input.context_packet.user_text or "").strip()
    return _PromptFlags(
        source=source,
        user_text=raw_ask or packet_ask,
        has_attachments=has_attachments,
        social_synthesis=_needs_social_synthesis(
            task_kind=task_input.context_packet.task_kind,
            source=source,
        ),
        content_transform=content_transform,
    )


def build_formatter_dialog_messages(task_input: FormatterInput) -> tuple[Message, ...]:
    """История хода для formatter — живыми репликами, а не строкой в JSON (SPEC-003 §5).

    Четыре свойства, которые нельзя потерять:

    * история нужна **на каждом** ходе, а не только там, где нет черновика воркера:
      писатель обязан знать, о чём диалог, даже когда воркер уже дал материал. Прежнее
      ``if source`` давало модели полный ответ без единой реплики истории — отсюда
      «не помнит, о чём мы говорили» и ответы мимо уточняющего вопроса;
    * при вложениях без отсылки к prior остаются только реплики пользователя: прежние
      ответы ассистента о других файлах не должны становиться задачей этого хода;
      prior-bound follow-up («а что со штрафами?») при том же fence держит обе роли —
      иначе длинный разбор файла забывается (alive dialog hold);
    * социальный синтез (``source`` пуст) видит только речь пользователя — прошлое
      уточнение ассистента не превращается в задание (055);
    * лимит — в **токенах** реестра модели; overflow → extractive ``system``/``compaction``
      с головой треда, а не молчаливый drop ранних ходов (I23 / ADR 0028). Реплика не
      режется посреди текста (I5). Если самый новый ход один не помещается, окно не
      обнуляется: остаются целые реплики пользователя, чтобы тема треда не исчезла.
    """
    flags = _prompt_flags(task_input)
    window = task_input.dialog_window
    if window is None or not window.turns:
        return ()
    messages = history_messages(window)
    if flags.has_attachments and not task_input.refers_to_prior:
        # A fresh file ask must not inherit an answer about another file.
        messages = tuple(message for message in messages if message.role == "user")
    elif flags.social_synthesis and not task_input.refers_to_prior:
        # A self-contained spoken turn keeps only the newest statement as the open-thread
        # fact, so a stale clarification cannot become this turn's job (055). A prior-bound
        # spoken turn is not narrowed at all: what it refers to is the dialog itself, so it
        # reads the same whole turns every other writer path reads — nothing is filtered by
        # content.
        messages = _with_last_assistant_answer(messages, window)
    limited = limit_history_with_compaction(messages, max_tokens=FORMATTER_DIALOG_MAX_TOKENS)
    if not limited:
        return _whole_user_turns(messages)
    # A kept window with no assistant reply while the thread has one means the budget
    # dropped the referent: the writer then sees a lone ask and answers as if the thread
    # had just started (live 2026-11-25: a follow-up arrived with «Теперь про штрафы.»
    # and nothing else). Dropping the oversized answer is allowed (a message is never
    # clipped, I5); dropping the topic is not, so the asks become the spine instead.
    # A prior-bound turn (spoken or file follow-up) is the opposite defect: a user-only
    # spine erases the assistant side of the exchange the ask refers to — keep what the
    # budget held. Compaction (``system``/``compaction``) may carry an early assistant
    # constraint without a live ``assistant`` role — that still counts as retaining the
    # referent.
    has_assistant = any(message.role == "assistant" for message in messages)
    kept_assistant = any(message.role == "assistant" for message in limited)
    kept_compaction = any(message.origin == "compaction" for message in limited)
    if has_assistant and not kept_assistant and not kept_compaction:
        if task_input.refers_to_prior and (flags.social_synthesis or flags.has_attachments):
            return limited or _whole_user_turns(messages)
        return _whole_user_turns(messages) or limited
    return limited


def _with_last_assistant_answer(
    messages: tuple[Message, ...],
    window: DialogTurnWindow,
) -> tuple[Message, ...]:
    """User asks plus the newest assistant answer, in thread order.

    A spoken turn must know the thread is already open; without its own last replica the
    writer re-greeted on every second turn (20/20 live). Older assistant replicas stay
    out, and so does an answer followed by a newer ask: a stale clarification read as this
    turn's material is the same defect as a stale ``prior_context`` (055). The rule is
    positional, not phrased — the newest answer is the thread's state.

    The answer is read from the raw window, not from ``history_messages``: that translator
    drops any replica carrying a service envelope (I4), which is exactly the field case —
    an answer that quoted a fence would otherwise erase the thread fact again.
    """
    asks = tuple(message for message in messages if message.role == "user")
    turns = DialogCorrectionPolicy.redact_superseded(window.turns)
    # Newest *statement* answer is thread state. An unanswered slot question
    # («Как к тебе обращаться?») is not — ``prior_window`` often ends on it because
    # THIS ask sits only in ``user_text`` (exclude_trailing_user). Keeping the slot
    # question made the writer invent «разговора не было» over a live dialog (alive
    # 2026-12-01). Walk past trailing questions the same way we drop them when a
    # newer user turn already follows (055).
    last: int | None = None
    answer = ""
    for index in range(len(turns) - 1, -1, -1):
        if turns[index].role != "assistant":
            continue
        candidate = _safe_prior_answer(turns[index].content)
        if not candidate:
            continue
        if candidate.rstrip().endswith("?"):
            continue
        last = index
        answer = candidate
        break
    if last is None or not answer:
        # Nothing a human may see survived (slot question / protocol only): the state
        # fact ``phatic_opening`` still opens the thread, and no empty message is built.
        return asks
    asks_after = sum(1 for turn in turns[last + 1 :] if turn.role == "user")
    # A newer ask sits after a long prior: keep only a short statement as thread state
    # (address ack); drop longer agendas — those are not this turn's job (055).
    if asks_after and len(answer) > FORMATTER_SOCIAL_PRIOR_ACK_MAX_CHARS:
        return asks
    prior = Message(role="assistant", origin="history", content=answer)
    return (*asks, prior)


def _safe_prior_answer(content: str) -> str:
    """Own answer as the writer may re-read it: unwrapped, de-jargoned, elided, non-empty.

    Envelopes come from our own plumbing (a worker may have answered with a copied
    fence); internal field names are our vocabulary, not speech (020). A long answer is
    elided with a measured marker rather than dropped — a dropped answer is the blindness
    that made the next turn re-greet.
    """
    text = UntrustedEnvelopePolicy.unwrap(content)
    if not text:
        return ""
    text = InternalVocabularyPolicy.sanitize_text(text).strip()
    if not text:
        return ""
    return _clip(text, FORMATTER_SOCIAL_PRIOR_MAX_CHARS)


def _whole_user_turns(messages: tuple[Message, ...]) -> tuple[Message, ...]:
    """Fallback when the window lost every assistant reply: keep the asks whole.

    ``limit_history_with_compaction`` returns nothing when the newest message does not fit,
    and it can return a lone ask when an oversized answer sits between two asks; either
    way a long assistant message erased the thread (live 2026-11-25). Dropping that answer
    is allowed (a message is never clipped, I5), but dropping the user's asks makes the
    writer blind to the topic. When the window is user-only already, returning nothing is
    the honest outcome and the caller handles it.
    """
    asks = tuple(message for message in messages if message.role == "user")
    if not asks or asks == messages:
        return ()
    return limit_history_with_compaction(asks, max_tokens=FORMATTER_DIALOG_MAX_TOKENS)


def build_formatter_prompt_parts(
    task_input: FormatterInput,
    *,
    system_identity: str,
    user_content: str,
    project_agents_md: str = "",
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> PromptAssemblyParts:
    """Собрать промпт formatter через единственного владельца контекста хода (SPEC-003 §4).

    До этой волны форматер собирал ``PromptAssemblyParts`` сам: история клалась в JSON-пейлоад
    строкой, а блоки ``KNOWN FACTS``/``ACTIVE DOCUMENT`` не попадали в промпт вообще — то есть
    «как зовут пользователя» и «с каким файлом идёт ход» форматер узнавал только из черновика
    воркера или из обрезков истории. Теперь порядок блоков и роли — у ``TurnContext``.

    Пейлоад и wire не меняются: ``user_content`` остаётся тем же
    ``<formatter_input>{...}</formatter_input>``, а новые блоки приходят секциями context-тира.
    Пустой профиль/неизмеренное состояние — блок не рисуется (молчание, а не догадка).
    """
    context = TurnContext(
        persona_text=system_identity,
        user_text=(task_input.context_packet.user_text or "").strip(),
        facts=task_input.profile_facts,
        recent_notes=task_input.recent_notes,
        history=build_formatter_dialog_messages(task_input),
        state=task_input.turn_state,
    )
    parts = context.to_prompt_parts(
        project_agents_md=project_agents_md,
        user_content=user_content,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    notes_outcome = classify_recent_notes(task_input.recent_notes)
    if notes_outcome is not None:
        # D4b-3: the outcome is classified from the same predicate that renders the block,
        # so a rendered block cannot hide a pin withheld by the I4 marker guard. ``None``
        # (no pins at all) calls nothing: a drop label is not "an ordinary turn".
        agent_metrics.record_memory_notes_block(outcome=notes_outcome)
    return parts


def build_formatter_user_payload(task_input: FormatterInput) -> dict[str, object]:
    """Minimal hot payload: final_text + user_text + style_hint + task_kind (+ gated extras).

    When worker ``final_text`` is present it is authoritative *for facts* — do NOT
    re-dump the attachment fence (065). The user's ask travels in ``user_text`` on
    **every** turn, including a turn with a worker draft: without it the writer
    presented the draft without knowing the question, so a follow-up («а второй
    пункт?», «почему?») was answered as if the thread had just started (live
    2026-11-25). ``final_text`` stays the answer body — it never absorbs the ask,
    which is what made the old echo bug (055).

    Social without a worker draft must NOT put ``user_text`` into ``final_text``:
    that made Formatter echo the greeting as a card instead of replying (055).
    """
    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or "und"
    flags = _prompt_flags(task_input)
    source = flags.source
    user_text = flags.user_text
    task_kind = task_input.context_packet.task_kind
    content_transform = flags.content_transform
    social_synthesis = flags.social_synthesis
    has_attachments = flags.has_attachments
    # Empty final_text signals "compose a reply". NEVER fall back to user_text:
    # when the worker failed/empty that made Formatter echo the ask as the answer
    # (live chat 2026-11-11; same class as social echo — 055). Stimulus stays in
    # ``user_text`` below when ``source`` is empty.
    final_text = "" if social_synthesis else source

    from palatium_ai.domain.policies.formatter_memory_merge import FormatterMemoryMergePolicy

    merge = FormatterMemoryMergePolicy.decide(
        memory_hints=task_input.memory_hints,
        has_source_content=bool(source),
        hit_kinds=task_input.memory_hint_kinds or None,
        content_transform=content_transform,
    )
    memory_block = "\n".join(f"- {h}" for h in merge.hints) if merge.hints else ""

    payload: dict[str, object] = {
        "final_text": final_text,
        # The ask is context, not the body: present on every turn, including one where
        # the worker draft is the answer. Empty stays empty (never a fabricated ask).
        "user_text": user_text,
        "style_hint": resolve_style_hint(task_input),
        "task_kind": task_kind,
        "response_shape": task_input.context_packet.response_shape,
        "response_locale": locale,
        # Same policy call as ``align_formatter_meta``: the instruction the model gets and
        # the value stamped into meta cannot drift apart (W7, 055).
        "verbosity_budget": VerbosityPolicy.for_transformation(task_input.transformation),
        "format_hints": {
            "requires_review": task_input.requires_review,
            "requires_user_choice": task_input.requires_user_choice,
            "underspecification_kind": task_input.underspecification_kind,
            "revision_feedback": task_input.revision_feedback,
        },
    }
    if task_input.phatic_opening is not None and task_kind == "social_conversation":
        # Server fact, not a wording hint: ``opening`` licenses a greeting, ``prior`` says
        # the thread is already open. Only a phatic turn pays for it in the payload.
        payload["phatic_opening"] = task_input.phatic_opening
    if content_transform:
        # Explicit intent for the composer: transform this text, do not answer a topic.
        payload["transformation"] = task_input.transformation
    if not source and has_attachments:
        # История хода больше не поле пейлоада: она приходит живыми репликами перед
        # <formatter_input> (``build_formatter_dialog_messages``, SPEC-003 §5).
        # Budget per fence, never by head+tail on the joined blob: that dropped the
        # second file's ``source=attachment:<id>:<name>`` header while keeping an
        # unlabeled text tail, so the model reported "only one document" and asked
        # the user to re-upload a file that was already there (055, 020, 065).
        payload["attached_files"] = budget_untrusted_text(
            task_input.context_packet.untrusted_context or "",
            max_chars=FORMATTER_ATTACHMENT_MAX_CHARS,
        )
    if memory_block:
        # Provenance label (Anthropic/Copilot Memory 2026): facts are about the
        # *user*, never assistant self-identity. Structural, not a phrase list.
        payload["user_facts"] = f"About the user (not the assistant):\n{memory_block}"
    return payload


def formatter_attachment_stats(
    task_input: FormatterInput,
    user_payload: dict[str, object],
) -> dict[str, object]:
    """Fence vs delivered chars — attachment loss must be observable, not silent (040, 065)."""
    fence = task_input.context_packet.untrusted_context or ""
    delivered = str(user_payload.get("attached_files") or "")
    return {
        "attachment_fences": count_fence_blocks(fence),
        "attachment_fence_chars": len(fence),
        "attachment_payload_chars": len(delivered),
        # Fence present but nothing delivered is a by-design omission (worker draft is SoT);
        # delivered-but-shorter means the budget dropped text the model cannot recover.
        "attachment_budget_trimmed": bool(delivered) and len(delivered) < len(fence),
    }


def build_formatter_user_message(payload: dict[str, object]) -> str:
    """XML-wrap dynamic JSON (Anthropic/OpenAI: separate instructions from data)."""
    body = json.dumps(payload, ensure_ascii=False)
    return f"<formatter_input>\n{body}\n</formatter_input>"


def resolve_style_hint(task_input: FormatterInput) -> FormatterStyleHint:
    """Compact composition hint — closed Literal, not a phrase list (055).

    Order matters: an explicit user decision (choice / clarify / reformat / revise)
    wins; then social synthesis (no worker draft); then generation tags from Intent;
    then the worker answer's own shape — a single structure-free paragraph is shown
    as prose, never compiled into sections.
    """
    early = _style_hint_from_turn_axes(task_input)
    if early is not None:
        return early
    source = (task_input.worker_summary or "").strip()
    if _needs_social_synthesis(
        task_kind=task_input.context_packet.task_kind,
        source=source,
    ):
        return "social_reply"
    if task_input.context_packet.task_kind == "response_formatting":
        return "restructure_sections_icons"
    transform_hint = _style_hint_from_transform(task_input)
    if transform_hint is not None:
        return transform_hint
    if (task_input.revision_feedback or "").strip():
        return "revise_keep_structure"
    return _style_hint_from_capabilities_and_shape(task_input, source)


def _style_hint_from_turn_axes(task_input: FormatterInput) -> FormatterStyleHint | None:
    """Choice / open-text axes beat every other composition hint."""
    if task_input.requires_user_choice or task_input.underspecification_kind == "discrete_choice":
        return "choice_cards"
    if task_input.underspecification_kind == "open_text":
        return "clarify_open"
    return None


def _style_hint_from_transform(task_input: FormatterInput) -> FormatterStyleHint | None:
    """Transform / explicit response_shape beat worker-shape preservation.

    Otherwise «красивое форматирование» / «тезисный анализ» painted the OCR dump
    as plain_text.
    """
    transformation = TransformPolicy.coerce(task_input.transformation)
    if transformation == "restructure":
        return "restructure_sections_icons"
    if TransformPolicy.needs_reason_over_prior(transformation):
        return "brand_sections_icons"
    if task_input.context_packet.response_shape != "auto":
        return "brand_sections_icons"
    return None


def seals_verbatim_body(task_input: FormatterInput) -> bool:
    """Single SoT call: the worker body *is* the answer (OCR / extract / «дай текст»).

    Thin adapter over ``FileReferencePolicy.seals_thread_file_body`` so the Formatter's
    three readers (style hint, fast-path signals, deterministic emit) ask the same
    question of the same axes. The rule itself — Intent ``verbatim_extraction`` ∩ a
    non-synthesis ``response_shape`` — stays in the domain policy (055); this function
    must not restate it, or one reader can drift from the others.
    """
    from palatium_ai.domain.policies.file_reference import FileReferencePolicy

    return FileReferencePolicy.seals_thread_file_body(
        candidate_capabilities=task_input.context_packet.candidate_capabilities,
        response_shape=task_input.context_packet.response_shape,
    )


def _style_hint_from_capabilities_and_shape(
    task_input: FormatterInput,
    source: str,
) -> FormatterStyleHint:
    """Capability tags and worker body shape — last resort after turn/transform axes."""
    # Extract / full-text asks: worker body is the deliverable — do not brand-restructure.
    # Shared seal SoT (capability ∩ response_shape); analysis shapes never seal (055).
    if seals_verbatim_body(task_input):
        return "plain_text"
    caps = {cap.strip().lower() for cap in task_input.context_packet.candidate_capabilities}
    if DOCUMENT_GENERATION_CAPABILITY in caps:
        return "document_generation"
    if CONTENT_GENERATION_CAPABILITY in caps:
        return "content_generation"
    # Incomplete / edge-clipped dumps must be rewritten, never shown as-is (055).
    if looks_like_incomplete_worker_dump(source):
        return "brand_sections_icons"
    if preserve_worker_shape(source):
        return "plain_text"
    return "brand_sections_icons"


def looks_like_incomplete_worker_dump(source: str) -> bool:
    """True when the worker body carries a truncation/dump marker (structural, 055)."""
    if not source:
        return False
    lowered = source.lower()
    return any(marker in lowered for marker in _INCOMPLETE_DUMP_MARKERS)


def preserve_worker_shape(source: str) -> bool:
    """True when the worker body already has a shape Formatter must not brand-restructure.

    Structured GFM (headings / lists / fences) is preserved at any length: a brand
    LLM pass would rewrite an already-streamed draft and flash a thinner answer
    (040 layout_shift / single-writer). Length only gates multi-paragraph plain
    prose, where an icon-section compile can still help dense walls of text.
    """
    if not source:
        return False
    para_count = plain_paragraph_count(source)
    if para_count == 1:
        return True
    # Headings, lists, fences — the worker shape *is* the deliverable.
    if para_count is None:
        return True
    return len(source) >= SUBSTANTIVE_USER_PAYLOAD_CHARS and para_count >= 2


def _needs_social_synthesis(*, task_kind: str, source: str) -> bool:
    """Live social has no worker draft — Formatter must compose the reply, not echo."""
    return task_kind == "social_conversation" and not source.strip()


def _clip(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars <= 24:
        return text[:max_chars]
    head = max_chars // 2
    tail = max_chars - head - 15
    return f"{text[:head]}\n…[truncated]…\n{text[-tail:]}"


def _decode_phatic_opening(raw: str | None) -> PhaticOpeningKind | None:
    """Wire value → thread fact; anything else is ``None`` (the wording check still runs).

    Unknown values are not coerced: a typo must not license a greeting, and the closed set
    lives in the domain policy (one owner, no drift).
    """
    if raw == "opening":
        return "opening"
    if raw == "prior":
        return "prior"
    return None


def _decode_profile_facts(raw: str | None) -> tuple[ProfileFact, ...]:
    """Профиль из контекста: битая запись отбрасывается поштучно, а не целиком.

    ``ProfileFact`` строгий (потолок доверия ADR 0008 §2), поэтому одна испорченная запись
    не должна отменять остальные факты хода — и не должна превращаться в догадку.
    """
    try:
        parsed = json.loads(raw or "[]")
    except ValueError, TypeError:
        return ()
    if not isinstance(parsed, list):
        return ()
    facts: list[ProfileFact] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            facts.append(ProfileFact.model_validate(item))
        except ValueError:
            continue
    return tuple(facts)


def _decode_turn_state(raw: str | None, *, task_id: str) -> TurnState | None:
    """Состояние хода из контекста; испорченное — не блок, а отсутствие подсказки."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return TurnState.model_validate_json(text)
    except ValueError:
        # Состояние хода — подсказка о документе, а не данные ответа: без него ход идёт как
        # раньше (блок ACTIVE DOCUMENT не рисуется), догадка не подставляется.
        logger.warning("formatter.turn_state.invalid", task_id=task_id)
        return None


def _decode_worker_result(raw: str | None, *, task_id: str) -> WorkerResult | None:
    """Измеренный ``WorkerResult`` хода; испорченная запись — «не измерено», не догадка.

    ``None`` (пустая строка / сбой разбора) означает «замера нет» — третье состояние,
    отличное от «findings = 0» (I7/I19). Подставлять пустой результат нельзя: grounded-рендер
    тогда честно уйдёт в LLM-путь, а не нарисует пустой документ.
    """
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return WorkerResult.model_validate_json(text)
    except ValueError:
        logger.warning("formatter.worker_result.invalid", task_id=task_id)
        return None


def _decode_provenance(raw: str | None, *, task_id: str) -> ProvenanceState:
    """The node's measured provenance from the wire — never a default that flatters.

    Absent means "no check applied": the honest third state, not ``verified``. A value
    outside the closed set is a defect, so it is logged (without the value — the wire can
    hold user text) and degrades to the same state: a label is a measurement (ADR 0022).
    """
    from palatium_ai.domain.policies.provenance import PROVENANCE_STATES

    value = (raw or "").strip()
    if value in PROVENANCE_STATES:
        return cast("ProvenanceState", value)
    if value:
        logger.warning("formatter.provenance.invalid", task_id=task_id)
    return "not_applicable"


def _decode_resolved_disposition(raw: str | None) -> ResolvedUncertaintyDisposition | None:
    """Resolved disposition from the wire; ``unknown`` and typos decode to ``None``.

    The assumption notice is licensed only by ``default_with_mark`` (ADR 0023), so a
    value outside the owner's vocabulary must switch the axis *off*, not on.
    """
    from palatium_ai.domain.policies.uncertainty import RESOLVED_DISPOSITIONS

    value = (raw or "").strip()
    if value not in RESOLVED_DISPOSITIONS:
        return None
    return cast("ResolvedUncertaintyDisposition", value)


def _decode_assumption_code(raw: str | None) -> AssumptionBasis | None:
    """Closed basis code from the wire; an unknown code drops the explanation only."""
    from palatium_ai.domain.policies.uncertainty import ASSUMPTION_BASIS_CODES

    value = (raw or "").strip()
    if value not in ASSUMPTION_BASIS_CODES:
        return None
    return cast("AssumptionBasis", value)


def _decode_str_tuple(raw: str | None) -> tuple[str, ...]:
    """Tuple of strings from a JSON array; a malformed value becomes "nothing named"."""
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except ValueError, TypeError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed)


def _decode_missing_scope(raw: str | None) -> MissingScope:
    """Closed vocabulary from the wire; anything else falls back to answer coverage.

    The default is the conservative one: a scope we could not parse must not license
    «в документе не указано», because that sentence claims a document-wide absence.
    """
    value = (raw or "").strip()
    if value in ("coverage", "document", "partial_read"):
        return cast("MissingScope", value)
    return "coverage"


def decode_formatter_input(input_context: dict[str, str]) -> FormatterInput:
    """Восстанавливает FormatterInput из AgentInput.context."""
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.memory.turns import DialogTurnWindow

    packet = ContextPacket.model_validate_json(input_context["context_packet_json"])
    locale = ReplyLocalePolicy.normalize(input_context.get("response_locale")) or "und"

    dialog_window: DialogTurnWindow | None = None
    raw_dw = input_context.get("dialog_window_json") or ""
    if raw_dw:
        try:
            dialog_window = DialogTurnWindow.model_validate_json(raw_dw)
        except ValueError, TypeError:
            dialog_window = None

    memory_hints: tuple[str, ...] = ()
    raw_mh = input_context.get("memory_hints_json") or "[]"
    try:
        parsed_mh = json.loads(raw_mh)
        if isinstance(parsed_mh, list):
            memory_hints = tuple(str(h) for h in parsed_mh)
    except ValueError, TypeError:
        memory_hints = ()

    memory_hint_kinds: tuple[str, ...] = ()
    raw_mhk = input_context.get("memory_hint_kinds_json") or "[]"
    try:
        parsed_mhk = json.loads(raw_mhk)
        if isinstance(parsed_mhk, list):
            memory_hint_kinds = tuple(str(k) for k in parsed_mhk)
    except ValueError, TypeError:
        memory_hint_kinds = ()

    profile_facts = _decode_profile_facts(input_context.get("profile_facts_json"))
    turn_state = _decode_turn_state(input_context.get("turn_state_json"), task_id=packet.task_id)
    worker_result = _decode_worker_result(input_context.get("worker_result_json"), task_id=packet.task_id)

    return FormatterInput(
        task_id=input_context.get("_task_id", packet.task_id),
        context_packet=packet,
        worker_summary=input_context.get("worker_summary") or "",
        worker_result=worker_result,
        worker_missing=_decode_str_tuple(input_context.get("worker_missing_json")),
        worker_missing_scope=_decode_missing_scope(input_context.get("worker_missing_scope")),
        critic_summary=input_context.get("critic_summary") or "",
        requires_review=input_context.get("requires_review", "false").lower() == "true",
        requires_user_choice=input_context.get("requires_user_choice", "false").lower() == "true",
        underspecification_kind=input_context.get("underspecification_kind", "none"),
        revision_feedback=input_context.get("revision_feedback") or None,
        response_locale=locale,
        dialog_window=dialog_window,
        memory_hints=memory_hints,
        memory_hint_kinds=memory_hint_kinds,
        recent_notes=_decode_str_tuple(input_context.get("recent_notes_json")),
        transformation=TransformPolicy.coerce(input_context.get("transformation")),
        prior_context=input_context.get("prior_context") or None,
        phatic_opening=_decode_phatic_opening(input_context.get("phatic_opening")),
        refers_to_prior=input_context.get("refers_to_prior", "false").lower() == "true",
        has_thread_files=input_context.get("has_thread_files", "false").lower() == "true",
        raw_user_text=str(input_context.get("raw_user_text") or "").strip(),
        allow_worker_fallback=input_context.get("allow_worker_fallback", "true").lower() != "false",
        # ADR 0022/0023: the measured trust state crosses the wire as data; dropping the
        # key here was the G12 seam — the boundary then stamped its field default.
        provenance=_decode_provenance(input_context.get("provenance"), task_id=packet.task_id),
        uncertainty_disposition=_decode_resolved_disposition(input_context.get("uncertainty_disposition")),
        uncertainty_reason=input_context.get("uncertainty_reason") or "",
        assumption_basis=_decode_assumption_code(input_context.get("assumed_basis")),
        profile_facts=profile_facts,
        turn_state=turn_state,
    )
