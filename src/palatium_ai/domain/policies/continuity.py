# src/palatium_ai/domain/policies/continuity.py

"""Единая политика непрерывности диалога.

IntentClassifier намеренно history-blind (Context Dumping anti-pattern).
ContinuityPolicy — единственный слой, который видит prior dialog и может:

1. Прикрепить prior_context к worker'ам (trust_prior_for_workers).
2. Подавить ложный HITL Intent на follow-up (suppress_intent_hitl).
3. Применить *операцию* continuity, которую Intent не может увидеть без истории:
   - format + prior + transformation∈{none,restructure} → response_formatting
   - format + prior + transformation∈{expand,shorten,rewrite} → knowledge_request
     with trust_prior (content change — not Formatter layout template)
     (кроме false format: Intent clarify-slot open_text/discrete_choice/choice
     или social_conversation — demote, без sticky rehydrate)
   - answer + refers_to_prior + clarification_needed → knowledge_request
     (history-blind Intent думает, что фактов нет, хотя они в prior)

Choice / underspecification remapping is owned solely by UserChoiceIntentPolicy
(called from Continuity after continuity ops). Continuity does not duplicate that axis.

Source polarity for prior_context (workers):
- Default: Contextualizer salient excerpt (user or assistant) / last assistant.
- Format / document: rich user paste (≥N chars and clearly richer than assistant)
  wins over thin assistant clarify/ack. Structural length heuristic — no phrase lists.
- Answer / anaphora after topic-switch: when last assistant dwarfs short user
  intents (code dump, long answer after a brief preference), prefer those user
  intents over the dump so workers see the referent, not the intervening topic.
- False clarify recovery: Contextualizer `clarify` with resolvable history
  (excerpt, refers_to_prior, or topic-switch user intents) → treat as `answer`.
- False new_topic recovery: Contextualizer `new_topic` while rewrite quotes prior
  or injects prior tokens absent from the raw ask → treat as `answer`
  (meta / anaphora mislabeled as independence).

Что ContinuityPolicy НЕ делает:
- Не переписывает task_kind в knowledge_request «потому что есть диалог».
- Не классифицирует phatic/social/capability — это зона Intent.
- Не эскалирует в Researcher / Critic LLM / HITL сама по себе.
- Не снимает requires_user_choice: exclusive selection остаётся HITL-карточками —
  кроме Contextualizer.choice_slot_filled: слот уже заполнен (completed HITL pick
  ИЛИ anaphora «на тему» / «об этом», значение которой есть в истории).

Clarify — исключение: ClarificationGatePolicy (единый gate в ``_finalize``) пропускает
clarification только с названным пробелом и confidence ≥ CLARIFY_MIN_CONFIDENCE;
Contextualizer ``clarify`` ниже порога → new_topic (классификация по Intent).

continuation_kind — сигнал о *зависимости от prior*, не о *типе задачи*.
requires_user_choice — сигнал Intent о *обязательном выборе*; Continuity форсит
suppress_intent_hitl=False when choice is required on trusted-prior paths.
underspecification_kind — форма незавершённости (none|open_text|discrete_choice);
discrete_choice сохраняется и не remap'ится в knowledge_request, кроме
choice_slot_filled (слот закрыт после клика по карточке).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.user_choice_intent import UserChoiceIntentPolicy
from palatium_ai.domain.memory.budget import DEFAULT_PROMPT_BUDGET
from palatium_ai.domain.policies.clarification import CLARIFY_MIN_CONFIDENCE, ClarificationGatePolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.rewrite_coverage import RewriteCoveragePolicy
from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import (
    ATTACHMENT_FOCUS_DEFAULT,
    ATTACHMENT_SCOPE_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    GROUNDING_DEFAULT,
    RESPONSE_SHAPE_DEFAULT,
    SUBSTANTIVE_USER_PAYLOAD_CHARS,
    TRANSFORMATION_DEFAULT,
    AttachmentFocus,
    AttachmentScope,
    ContinuationKind,
    FileReferenceKind,
    GroundingMode,
    ResponseShape,
    TaskKind,
    TransformationKind,
    UnderspecificationKind,
)
from palatium_ai.domain.types import IntentClassifierOutput

#: Intent ``attachment_scope`` values that mean the ask *explicitly* targets
#: upload identity (singular pick or whole set). Bare ``auto`` + ``thread_file``
#: is history-blind noise — Continuity demotes it (055 / evidence-first file axis).
_EXPLICIT_FILE_SCOPES: frozenset[AttachmentScope] = frozenset({"single", "all"})

#: Capabilities whose answer *is* prose about the turn's own upload. On such a turn the
#: answer cannot be honest without a verbatim anchor, so grounding may only be raised.
_ATTACHMENT_EVIDENCE_CAPS: frozenset[str] = frozenset({"draft", "summarize"})

if TYPE_CHECKING:
    from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
    from palatium_ai.domain.memory.turns import DialogTurnWindow

# Prefer user payload when it is clearly richer than assistant prior.
_USER_OVER_ASSISTANT_RATIO = 2
# Max short user intents to bundle under a topic-switched assistant dump.
_MAX_SHORT_USER_INTENTS = 4
_PRIOR_CAP = DEFAULT_PROMPT_BUDGET.worker_summary_max_chars
_HITL_RESUME_MARKER = "HITL_CHOICE_RESUME"
# Rewrite enrichment beyond typo/whitespace cleanup → depends on prior (055 structural).
_REWRITE_ENRICHMENT_MIN_CHARS = 24
_REWRITE_NOVEL_TOKEN_MIN_CHARS = 4


class EffectiveRoutingIntent(BaseModel):
    """Нормализованный routing intent после ContinuityPolicy (single source of truth)."""

    model_config = {"frozen": True}

    task_kind: TaskKind
    requires_mcp: bool = False
    requires_user_choice: bool = False
    underspecification_kind: UnderspecificationKind = "none"
    candidate_capabilities: tuple[str, ...] = ()
    grounding: GroundingMode = GROUNDING_DEFAULT
    grounding_reason: str = Field(default="", max_length=500)
    transformation: TransformationKind = TRANSFORMATION_DEFAULT
    #: Form of the answer body (auto = no explicit constraint). Presentation axis only:
    #: Continuity may remap task_kind, but never the requested form (ADR 0005).
    response_shape: ResponseShape = RESPONSE_SHAPE_DEFAULT
    #: Does the ask operate on a file already bound to the thread (storage re-read)?
    #: Defaults to ``none``; a fenced upload turn owns its own file (055).
    file_reference: FileReferenceKind = FILE_REFERENCE_DEFAULT
    continuation_kind: ContinuationKind = "new_topic"
    prior_context: str | None = Field(default=None, max_length=_PRIOR_CAP)
    # Intent may set requires_review due to history-blind clarify — suppress for follow-ups.
    suppress_intent_hitl: bool = False
    trust_prior_for_workers: bool = False
    reasoning: str = Field(min_length=1, max_length=2000)


class ContinuityPolicy:
    """Чистая доменная политика: Contextualizer + dialog + raw Intent → EffectiveRoutingIntent."""

    @staticmethod
    def _clip_prior(text: str | None) -> str | None:
        if text is None:
            return None
        stripped = text.strip()
        if not stripped:
            return None
        if len(stripped) <= _PRIOR_CAP:
            return stripped
        return stripped[:_PRIOR_CAP]

    @staticmethod
    def resolve_effective_user_text(
        *,
        raw_user_text: str,
        rewritten_query: str,
        has_turn_attachments: bool,
        continuation_kind: ContinuationKind | None = None,
    ) -> str:
        """Pick the ask text workers/HITL see for this turn.

        When fenced uploads are present, keep the raw user ask. Contextualizer is
        attachment-blind and will anaphora-bind prior assistant topics into
        ``rewritten_query`` («дай сводку» → prior file summary), which then
        frames Researcher and option synthesizer away from the new document (055).

        A rewrite may *enrich* an underspecified ask, never *replace* it: if it
        dropped the user's own request, the raw ask wins (see
        ``rewrite_preserves_ask``). Without this a mis-rewrite turns every
        follow-up into the previous question and the turn is answered for an ask
        the user never made. Partial loss is the same defect one clause down: the
        rewrite kept the topic but dropped a requirement («покажи отчёт **и дай
        рекомендации**»), so ``RewriteCoveragePolicy`` rebuilds the ask from the
        user's own sentence (D2).

        A ``new_topic`` ask is complete without history by contract, so a rewrite
        that balloons it adds requirements the user never spoke; the raw ask is
        the effective ask there as well. Prior-bound answers/formats keep their
        enrichment: naming the referent is the rewrite's job.

        Typed HITL choice resume is machine routing, not the worker ask: always
        prefer ``rewritten_query`` (goal + selected slot). Sticky rehydrate used
        to pin the envelope as the ask and the model re-emitted the prior menu.
        """
        from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy

        raw = raw_user_text.strip()
        rewritten = rewritten_query.strip()
        if ChoiceResumePolicy.try_parse_graph_user_text(raw) is not None:
            return rewritten or raw
        if has_turn_attachments and raw:
            return raw
        if not raw or not rewritten:
            return rewritten or raw
        coverage = RewriteCoveragePolicy.inspect(user_text=raw, rewritten=rewritten)
        if coverage.requirement_dropped:
            return raw
        if continuation_kind == "new_topic" and coverage.ballooned:
            return raw
        return rewritten

    @staticmethod
    def rewrite_preserves_ask(*, user_text: str, rewritten: str) -> bool:
        """True when a Contextualizer rewrite still concerns the user's own ask.

        Structural test, no phrase lists: at least one content-bearing token of the
        user turn (>= ``_ASK_TOKEN_MIN_CHARS``, alphanumeric) must survive as a
        prefix of some rewrite token, or as a single-edit near-match (typo
        tolerance: «завут»→«зовут»). The prefix fold also tolerates inflection
        ("сводку"→"сводка", "текст"→"текста") while keeping distinct stems apart.

        A rewrite that shares nothing with the ask replaced it: the model answered
        an earlier question ("покажи текст файла" → "Кто является истцом…"), which
        is the "replies with the previous answer" defect. Enrichment of an
        underspecified ask ("дай короткую сводку" → "Сводка причин роста цен")
        keeps at least one token and is allowed. An ask without content tokens is
        underspecified by construction — any enrichment is allowed.

        Inflation is a second structural signal: when the rewrite grows the ask past
        ``_REWRITE_MAX_GROWTH`` and keeps less than half of its content words, it is a
        topic substitution dressed as enrichment, not a rewrite of this ask. The raw
        ask then wins (055 blocking, no phrase lists).

        Implementation lives in ``RewriteCoveragePolicy`` (D2): coverage and the
        whole-ask canon share one token matcher, so they cannot drift.
        """
        return RewriteCoveragePolicy.rewrite_preserves_ask(user_text=user_text, rewritten=rewritten)

    @staticmethod
    def _quote_key(text: str) -> str:
        """Whitespace-collapsed form used for verbatim quote matching (C9).

        A quote is compared after collapsing runs of whitespace, because the stored turn
        and the model's copy may differ only in wrapping/indent; every other character
        must match, otherwise the string is prose, not a quote.
        """
        return " ".join(text.split())

    @classmethod
    def excerpt_is_grounded(cls, excerpt: str, dialog: DialogTurnWindow | None) -> bool:
        """True when ``excerpt`` is a verbatim substring of some dialog turn (C9).

        ``prior_assistant_excerpt`` is the one path where model prose reaches the writer
        without the rewrite gate, so it must be a *quote* — the prompt already asks for a
        quoted snippet, and a snippet that appears nowhere in the window is the model's
        own composition (the drift C9 measured). No dialog means no proof, and no proof
        means no passage (I7 fail-closed): the caller falls back to the raw last turn.
        """
        needle = cls._quote_key(excerpt)
        if not needle or dialog is None:
            return False
        return any(needle in cls._quote_key(turn.content) for turn in dialog.turns)

    @classmethod
    def prior_assistant_content(
        cls,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
    ) -> str | None:
        """Salient excerpt from Contextualizer (user or assistant), else last assistant.

        C9: the excerpt is accepted only as a verbatim quote of a dialog turn. An
        ungrounded excerpt is dropped rather than forwarded — the writer then sees the
        real last assistant reply, not the model's paraphrase of it.
        """
        if contextualizer is not None:
            excerpt = contextualizer.prior_assistant_excerpt
            if isinstance(excerpt, str) and excerpt.strip():
                candidate = excerpt.strip()
                if cls.excerpt_is_grounded(candidate, dialog):
                    return candidate
        return ContinuityPolicy.last_assistant_from_dialog(dialog)

    @staticmethod
    def last_assistant_from_dialog(dialog: DialogTurnWindow | None) -> str | None:
        """Raw last assistant turn in the window (ignores Contextualizer excerpt)."""
        if dialog is None:
            return None
        for turn in reversed(dialog.turns):
            if turn.role == "assistant" and turn.content.strip():
                return turn.content.strip()
        return None

    @staticmethod
    def prior_user_content(
        dialog: DialogTurnWindow | None,
        *,
        min_chars: int = SUBSTANTIVE_USER_PAYLOAD_CHARS,
    ) -> str | None:
        """Most recent substantive user turn (document / payload), if any."""
        if dialog is None:
            return None
        threshold = max(1, min_chars)
        for turn in reversed(dialog.turns):
            if turn.role != "user":
                continue
            text = turn.content.strip()
            if not text or _HITL_RESUME_MARKER in text:
                continue
            if len(text) >= threshold:
                return text
        return None

    @classmethod
    def recent_short_user_intents(
        cls,
        dialog: DialogTurnWindow | None,
        *,
        max_chars: int = SUBSTANTIVE_USER_PAYLOAD_CHARS,
        max_items: int = _MAX_SHORT_USER_INTENTS,
    ) -> tuple[str, ...]:
        """Recent short user turns (preferences / asks), oldest→newest, capped."""
        if dialog is None or max_items < 1:
            return ()
        cap = max(1, max_chars)
        selected: list[str] = []
        for turn in reversed(dialog.turns):
            if turn.role != "user":
                continue
            text = turn.content.strip()
            if not text or _HITL_RESUME_MARKER in text:
                continue
            if len(text) >= cap:
                continue
            selected.append(text)
            if len(selected) >= max_items:
                break
        selected.reverse()
        return tuple(selected)

    @classmethod
    def topic_switch_user_prior(
        cls,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
    ) -> str | None:
        """User-intent bundle when last assistant is a long topic dump vs short asks.

        Structural only: len(last_assistant) ≥ max(2× longest short user, payload floor).
        Covers anaphora to earlier user facts after an intervening long assistant turn.
        """
        intents = cls.recent_short_user_intents(dialog)
        if not intents:
            return None
        last_asst = (cls.last_assistant_from_dialog(dialog) or assistant_prior or "").strip()
        if not last_asst:
            return None
        longest = max(len(text) for text in intents)
        threshold = max(longest * _USER_OVER_ASSISTANT_RATIO, SUBSTANTIVE_USER_PAYLOAD_CHARS)
        if len(last_asst) < threshold:
            return None
        return cls._clip_prior("\n".join(intents))

    @classmethod
    def should_recover_false_clarify(
        cls,
        *,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
    ) -> bool:
        """True when history can resolve the ask — Contextualizer over-clarified."""
        if contextualizer is None:
            return False
        has_history = assistant_prior is not None or cls.prior_user_content(dialog, min_chars=1) is not None
        if not has_history:
            return False
        if (contextualizer.prior_assistant_excerpt or "").strip():
            return True
        if contextualizer.refers_to_prior:
            return True
        return cls.topic_switch_user_prior(dialog, assistant_prior) is not None

    @classmethod
    def should_recover_false_new_topic(
        cls,
        *,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
        user_text: str | None = None,
    ) -> bool:
        """True when Contextualizer claimed new_topic but the ask still depends on prior.

        Structural only (055): quoted prior excerpt, or a rewrite that injects prior
        tokens absent from the raw user turn (meta / anaphora mislabeled as new_topic).
        """
        if contextualizer is None or contextualizer.continuation_kind != "new_topic":
            return False
        has_history = assistant_prior is not None or cls.prior_user_content(dialog, min_chars=1) is not None
        if not has_history:
            return False
        if contextualizer.refers_to_prior:
            return True
        if (contextualizer.prior_assistant_excerpt or "").strip():
            return True
        if user_text is None or not assistant_prior:
            return False
        return cls._rewrite_depends_on_prior(
            user_text=user_text,
            rewritten=contextualizer.rewritten_query,
            prior=assistant_prior,
        )

    @staticmethod
    def _rewrite_depends_on_prior(*, user_text: str, rewritten: str, prior: str) -> bool:
        """True when rewritten_query adds prior material beyond mechanical cleanup."""
        raw = " ".join(user_text.lower().split())
        rw = " ".join(rewritten.lower().split())
        if not raw or not rw:
            return False
        if rw == raw:
            return False
        if raw in rw and len(rw) - len(raw) < _REWRITE_ENRICHMENT_MIN_CHARS:
            return False
        raw_tokens = set(raw.split())
        novel = [token for token in rw.split() if token not in raw_tokens and len(token) >= _REWRITE_NOVEL_TOKEN_MIN_CHARS]
        if not novel:
            return False
        prior_n = " ".join(prior.lower().split())
        return any(token in prior_n for token in novel)

    @classmethod
    def resolve_worker_prior(
        cls,
        *,
        assistant_prior: str | None,
        dialog: DialogTurnWindow | None,
        continuation_kind: ContinuationKind,
        trust_prior_for_workers: bool,
    ) -> str | None:
        """Choose source material for workers when continuity trusts prior.

        Format: rich user paste over thin assistant; else assistant.
        Answer: rich paste → LLM salient excerpt (≠ raw last assistant) →
        topic-switch user intents → assistant fallback.
        """
        if not trust_prior_for_workers:
            return cls._clip_prior(assistant_prior)
        if continuation_kind not in {"answer", "format"}:
            return cls._clip_prior(assistant_prior)

        asst = (assistant_prior or "").strip()
        user_rich = cls.prior_user_content(dialog)
        if user_rich is not None:
            if not asst:
                return cls._clip_prior(user_rich)
            if len(user_rich) >= max(
                len(asst) * _USER_OVER_ASSISTANT_RATIO,
                SUBSTANTIVE_USER_PAYLOAD_CHARS,
            ):
                return cls._clip_prior(user_rich)

        if continuation_kind == "format":
            return cls._clip_prior(assistant_prior)

        # answer: prefer Contextualizer excerpt when it is not just the raw last assistant
        last_raw = (cls.last_assistant_from_dialog(dialog) or "").strip()
        if asst and last_raw and asst != last_raw:
            return cls._clip_prior(asst)

        topic_user = cls.topic_switch_user_prior(dialog, assistant_prior)
        if topic_user is not None:
            return topic_user
        return cls._clip_prior(assistant_prior)

    @staticmethod
    def _prior_source_label(*, prior: str | None, assistant_prior: str | None) -> str:
        clipped_asst = ContinuityPolicy._clip_prior(assistant_prior)
        if prior is not None and prior and prior != clipped_asst:
            return "user_payload" if len(prior) >= SUBSTANTIVE_USER_PAYLOAD_CHARS else "user_intents"
        return "assistant"

    @classmethod
    def _finalize(
        cls,
        *,
        task_kind: TaskKind,
        requires_mcp: bool,
        requires_user_choice: bool,
        underspec: UnderspecificationKind,
        caps: tuple[str, ...],
        continuation_kind: ContinuationKind,
        prior_context: str | None,
        trust_prior_for_workers: bool,
        reasoning: str,
        confidence: float,
        grounding: GroundingMode = GROUNDING_DEFAULT,
        grounding_reason: str = "",
        transformation: TransformationKind = TRANSFORMATION_DEFAULT,
        response_shape: ResponseShape = RESPONSE_SHAPE_DEFAULT,
        file_reference: FileReferenceKind = FILE_REFERENCE_DEFAULT,
        clarify_underspec_default: bool = False,
        has_prior_dialog: bool = False,
        has_attachment_context: bool = False,
        user_text: str = "",
        force_suppress_hitl: bool = False,
    ) -> EffectiveRoutingIntent:
        """Apply UserChoiceIntentPolicy (sole choice-axis owner) then build routing intent."""
        if clarify_underspec_default and underspec == "none":
            clarified: UnderspecificationKind = "discrete_choice" if requires_user_choice else "open_text"
            underspec = clarified

        prior_present = bool((prior_context or "").strip())
        normalized = ClarificationGatePolicy.apply(
            UserChoiceIntentPolicy.normalize(
                IntentClassifierOutput(
                    task_kind=task_kind,
                    requires_mcp=requires_mcp,
                    requires_user_choice=requires_user_choice,
                    underspecification_kind=underspec,
                    candidate_capabilities=caps,
                    grounding=grounding,
                    grounding_reason=(grounding_reason or "")[:500],
                    transformation=TransformPolicy.coerce(transformation),
                    confidence=max(0.0, min(1.0, confidence)),
                    reasoning=(reasoning or "continuity")[:2000],
                )
            ),
            has_prior_dialog=has_prior_dialog or prior_present,
            has_attachment_context=has_attachment_context,
            user_text=user_text,
        )
        # Trusted-prior follow-ups suppress history-blind Intent review unless choice HITL.
        # Closed choice slots also suppress (trust may be false so sticky stays clear).
        suppress = (trust_prior_for_workers or force_suppress_hitl) and not normalized.requires_user_choice
        # Thread-file re-read is a content operation executed by the worker via MCP:
        # the Formatter template path cannot read storage, so it must not own this ask
        # (same reasoning as expand/shorten/rewrite → knowledge_request, 055).
        task_kind = normalized.task_kind
        requires_mcp = normalized.requires_mcp
        grounding = normalized.grounding
        grounding_reason = normalized.grounding_reason
        if file_reference == "thread_file":
            if task_kind == "response_formatting":
                task_kind = "knowledge_request"
            requires_mcp = True
        elif trust_prior_for_workers and grounding == "required":
            # Dialog prior *is* the evidence (correction / follow-up). Keeping
            # grounding=required forced empty search_knowledge → «нет данных»
            # over VEGA-9 in prior (W10 2b). Thread-file branch above stays required.
            grounding = "optional"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; continuity→optional (trusted dialog prior is evidence)")[
                :500
            ]
        grounding, grounding_reason = cls._clamp_attachment_grounding(
            grounding=grounding,
            grounding_reason=grounding_reason,
            capabilities=normalized.candidate_capabilities,
            has_attachment_context=has_attachment_context,
        )
        return EffectiveRoutingIntent(
            task_kind=task_kind,
            requires_mcp=requires_mcp,
            requires_user_choice=normalized.requires_user_choice,
            underspecification_kind=normalized.underspecification_kind,
            candidate_capabilities=normalized.candidate_capabilities,
            grounding=grounding,
            grounding_reason=grounding_reason,
            transformation=normalized.transformation,
            response_shape=response_shape,
            file_reference=file_reference,
            continuation_kind=continuation_kind,
            prior_context=cls._clip_prior(prior_context),
            suppress_intent_hitl=suppress,
            trust_prior_for_workers=trust_prior_for_workers,
            reasoning=normalized.reasoning,
        )

    @staticmethod
    def _clamp_attachment_grounding(
        *,
        grounding: GroundingMode,
        grounding_reason: str,
        capabilities: tuple[str, ...],
        has_attachment_context: bool,
    ) -> tuple[GroundingMode, str]:
        """A draft/summary of this turn's upload is grounded work — never ``optional``.

        Owner decision 2026-11-21 (fail-closed). ``draft``/``summarize`` over an attached
        file produce sentences *about that file*; allowing ``optional``/``none`` lets the
        model write them from plausibility alone, which is exactly the unanchored prose
        I2/I18 forbid. The clamp only raises, and it runs after the trusted-prior
        demotion above: the prior dialog is evidence for a *follow-up*, but it is not the
        file the user just attached.
        """
        if not has_attachment_context or grounding == "required":
            return grounding, grounding_reason
        asked = {cap.strip().lower() for cap in capabilities if cap.strip()}
        if not asked & _ATTACHMENT_EVIDENCE_CAPS:
            return grounding, grounding_reason
        reason = (
            f"{(grounding_reason or '').rstrip()}; attachment clamp→required "
            f"(attachment + {sorted(asked & _ATTACHMENT_EVIDENCE_CAPS)})"
        )
        return "required", reason[:500]

    @classmethod
    def resolve(
        cls,
        *,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        raw_intent: IntentClassifierOutput | None,
        has_turn_attachments: bool = False,
        user_text: str | None = None,
        thread_file_named: bool = False,
    ) -> EffectiveRoutingIntent:
        """Сводит continuity + Intent в один EffectiveRoutingIntent.

        ``has_turn_attachments``: this turn carries fenced upload text. Then
        workers must NOT bind prior assistant content, false ``discrete_choice``
        is cleared for every continuation kind, and callers should pin
        ``effective_user_text`` via ``resolve_effective_user_text`` (055).

        ``user_text``: raw turn ask (pre-rewrite). Used only to detect false
        ``new_topic`` when Contextualizer enriched the query from prior.

        ``thread_file_named``: the ask deterministically names a file this dialog
        holds (resolved in code, not by the model). Intent's ``file_reference`` is
        history-blind and advisory: Continuity promotes storage re-read only on
        code evidence (named) or on Intent's *explicit* plurality axis
        (``attachment_scope`` ∈ {single, all}) **and** a structural file-identity
        engagement in the ask (doc-role / name-pointer). Bare ``thread_file``+``auto``
        and Intent-only ``single``/``all`` over chat-text paste are demoted so dialog
        prior answers instead of a multi-file interrupt (055). A fenced upload turn
        still owns its own file (``has_turn_attachments``).
        """
        snap = _ResolveSnapshot.from_inputs(contextualizer=contextualizer, raw_intent=raw_intent)
        cls._apply_file_reference_axis(
            snap,
            thread_file_named=thread_file_named,
            has_turn_attachments=has_turn_attachments,
            user_text=user_text,
        )
        assistant_prior = cls._assistant_prior_after_rewrite_gate(
            snap,
            contextualizer=contextualizer,
            dialog=dialog,
            user_text=user_text,
        )
        if snap.choice_slot_filled:
            snap.requires_user_choice = False
            snap.underspec = "none"

        recovery_label = cls._recover_false_continuation(
            snap=snap,
            contextualizer=contextualizer,
            dialog=dialog,
            assistant_prior=assistant_prior,
            user_text=user_text,
        )
        # New upload owns file asks; drop assistant prior to avoid cross-file bleed (055).
        if has_turn_attachments:
            assistant_prior, recovery_label = cls._apply_attachment_turn(
                snap=snap,
                recovery_label=recovery_label,
            )

        # False Contextualizer ``format`` (PDF dump in dialog) must not override an
        # Intent clarify-slot or self-contained social ask — sticky rehydrate poison (055).
        # True format follow-ups keep Intent clarify with underspec=none / no choice.
        cls._demote_false_format(snap)

        formatted = cls._try_resolve_format(snap=snap, assistant_prior=assistant_prior, dialog=dialog)
        if formatted is not None:
            return formatted

        answered = cls._try_resolve_answer(
            snap=snap,
            assistant_prior=assistant_prior,
            dialog=dialog,
            recovery_label=recovery_label,
        )
        if answered is not None:
            return answered

        return cls._finalize_untrusted_prior(
            snap=snap,
            assistant_prior=assistant_prior,
            dialog=dialog,
            has_turn_attachments=has_turn_attachments,
            user_text=user_text,
        )

    @staticmethod
    def _apply_file_reference_axis(
        snap: _ResolveSnapshot,
        *,
        thread_file_named: bool,
        has_turn_attachments: bool,
        user_text: str | None = None,
    ) -> None:
        """Promote named thread files; demote Intent-only storage re-reads without evidence."""
        if thread_file_named:
            snap.file_reference = "thread_file"
            if snap.kind == "clarify":
                # The named file IS the referent: there is nothing left to clarify, and
                # a clarification turn would never dispatch the storage read (055).
                snap.kind = "answer"
            return
        if snap.file_reference != "thread_file" or has_turn_attachments:
            return
        # Intent said the ask is *not* about uploads — never keep a storage re-read
        # from a bare LLM guess (paste-text analysis with prior dialog files, 055).
        if snap.attachment_focus == "none":
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        if snap.attachment_scope not in _EXPLICIT_FILE_SCOPES:
            # Evidence-first file axis: Intent alone + auto scope cannot force a
            # storage re-read / file-choice card (living assistant — dialog first).
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        # Explicit singular/all without a named file still needs a structural
        # file-identity cue («документ» / «файл» / «название»). Otherwise a
        # history-blind Intent ``single`` over pasted chat text (or a correction
        # that merely *mentions* «договор») re-mints the same choice card (055).
        if not FileReferencePolicy.ask_engages_file_identity(user_text or ""):
            snap.file_reference = FILE_REFERENCE_DEFAULT

    @classmethod
    def _assistant_prior_after_rewrite_gate(
        cls,
        snap: _ResolveSnapshot,
        *,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        user_text: str | None,
    ) -> str | None:
        """Salient prior, cleared when Contextualizer replaced the user's ask (055)."""
        rewrite_replaced_ask = bool(
            contextualizer is not None
            and (user_text or "").strip()
            and not cls.rewrite_preserves_ask(
                user_text=user_text or "",
                rewritten=contextualizer.rewritten_query or "",
            )
        )
        if rewrite_replaced_ask:
            snap.kind = "new_topic"
            snap.refers_to_prior = False
            return None
        return cls.prior_assistant_content(contextualizer, dialog)

    @classmethod
    def _finalize_untrusted_prior(
        cls,
        *,
        snap: _ResolveSnapshot,
        assistant_prior: str | None,
        dialog: DialogTurnWindow | None,
        has_turn_attachments: bool,
        user_text: str | None,
    ) -> EffectiveRoutingIntent:
        """Clarify / Intent fallback when format and answer continuity did not own the turn.

        ``prior_context`` stays on the intent — it is dialog text, not worker evidence:
        Critic/Formatter read it for context circulation, while workers go through
        ``resolved_worker_prior_assistant_content``, which honours
        ``trust_prior_for_workers=False``. The trust axis, not the excerpt's presence,
        is what stopped Researcher answering a self-contained paste against a stale
        file refusal (055).
        """
        gate_prior = bool(assistant_prior and assistant_prior.strip()) or bool(dialog is not None and dialog.turns)
        gate_user = (user_text or "").strip()
        if snap.kind == "clarify":
            return cls._finalize(
                task_kind="clarification_needed",
                requires_mcp=False,
                requires_user_choice=snap.requires_user_choice,
                underspec=snap.underspec,
                caps=(),
                continuation_kind=snap.kind,
                prior_context=assistant_prior,
                trust_prior_for_workers=False,
                reasoning=f"continuity=clarify; {snap.intent_reasoning}",
                confidence=snap.ctx_confidence,
                grounding=snap.grounding,
                grounding_reason=snap.grounding_reason,
                transformation=snap.transformation,
                response_shape=snap.response_shape,
                file_reference=snap.file_reference,
                clarify_underspec_default=True,
                has_prior_dialog=gate_prior,
                has_attachment_context=has_turn_attachments,
                user_text=gate_user,
            )
        # Optional retrieval against an empty corpus after a long file dialog
        # degrades into «нет данных в материалах» over a paste-in-ask. required
        # stays required (retrieve-or-refuse). none stays none.
        # Only demote for substantive self-contained payloads (paste-in-ask).
        # Short asks and named thread-file re-reads must keep Intent grounding so
        # ExecutionPlanner can still file_reread / degrade instead of silent none.
        grounding = snap.grounding
        grounding_reason = snap.grounding_reason
        if grounding == "optional" and snap.file_reference != "thread_file" and len(gate_user) >= SUBSTANTIVE_USER_PAYLOAD_CHARS:
            grounding = "none"
            grounding_reason = (
                f"{(grounding_reason or '').rstrip()}; "
                "continuity→none (self-contained; user text / parametric knowledge is evidence)"
            )[:500]
        return cls._finalize(
            task_kind=snap.raw_task,
            requires_mcp=snap.requires_mcp,
            requires_user_choice=snap.requires_user_choice,
            underspec=snap.underspec,
            caps=snap.caps,
            continuation_kind=snap.kind,
            prior_context=assistant_prior,
            trust_prior_for_workers=False,
            reasoning=f"continuity={snap.kind}; trust intent: {snap.intent_reasoning}",
            confidence=snap.confidence,
            grounding=grounding,
            grounding_reason=grounding_reason,
            transformation=snap.transformation,
            response_shape=snap.response_shape,
            file_reference=snap.file_reference,
            has_prior_dialog=gate_prior,
            has_attachment_context=has_turn_attachments,
            user_text=gate_user,
        )

    @classmethod
    def _recover_false_continuation(
        cls,
        *,
        snap: _ResolveSnapshot,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
        user_text: str | None,
    ) -> str | None:
        """Remap history-blind Contextualizer kinds; return recovery label if any."""
        if snap.kind == "clarify" and cls.should_recover_false_clarify(
            contextualizer=contextualizer,
            dialog=dialog,
            assistant_prior=assistant_prior,
        ):
            snap.kind = "answer"
            snap.refers_to_prior = True
            return "recovered false clarify"
        if snap.kind == "clarify" and snap.ctx_confidence < CLARIFY_MIN_CONFIDENCE:
            # Guessed clarify costs a round-trip: classify from Intent alone.
            snap.kind = "new_topic"
            snap.refers_to_prior = False
            return None
        if snap.kind == "new_topic" and cls.should_recover_false_new_topic(
            contextualizer=contextualizer,
            dialog=dialog,
            assistant_prior=assistant_prior,
            user_text=user_text,
        ):
            snap.kind = "answer"
            snap.refers_to_prior = True
            return "recovered false new_topic"
        # Intent named a transform over prior (restructure / expand / …) but
        # Contextualizer labeled answer — without this, «красивое форматирование»
        # re-ran Researcher on the sticky file and painted the OCR dump again (055).
        if (
            snap.kind == "answer"
            and snap.refers_to_prior
            and snap.transformation != TRANSFORMATION_DEFAULT
            and bool((assistant_prior or "").strip())
        ):
            snap.kind = "format"
            return "recovered format from transformation axis"
        # Short follow-up after a substantive turn: Contextualizer often marks
        # answer+!refers (history-blind). Leaving trust=False cleared prior and,
        # with grounding=required, empty search_knowledge replaced a correct
        # stream with «нет данных…» while the shelf still held the files (055).
        # Long self-contained pastes stay independent (SUBSTANTIVE threshold).
        # Named / file-identity asks keep !refers so storage re-read owns the turn.
        if (
            snap.kind == "answer"
            and not snap.refers_to_prior
            and not snap.choice_slot_filled
            and snap.file_reference != "thread_file"
            and user_text is not None
            and 0 < len(user_text.strip()) < SUBSTANTIVE_USER_PAYLOAD_CHARS
            and bool((assistant_prior or "").strip())
            and not FileReferencePolicy.ask_engages_file_identity(user_text)
        ):
            snap.refers_to_prior = True
            return "recovered short follow-up over prior"
        return None

    @staticmethod
    def _apply_attachment_turn(
        *,
        snap: _ResolveSnapshot,
        recovery_label: str | None,
    ) -> tuple[None, str]:
        """Clear prior binding for a fenced upload turn; return (assistant_prior, label)."""
        if snap.kind in {"format", "clarify"}:
            snap.kind = "answer"
        snap.refers_to_prior = False
        snap.requires_user_choice = False
        snap.underspec = "none"
        # This turn carries its own fence; a storage re-read would fight it (055).
        snap.file_reference = FILE_REFERENCE_DEFAULT
        snap.caps = tuple(c for c in snap.caps if c != "user_choice")
        if snap.raw_task == "clarification_needed":
            snap.raw_task = "knowledge_request"
        return None, recovery_label or "attachment turn"

    @staticmethod
    def _demote_false_format(snap: _ResolveSnapshot) -> None:
        """Structural gate: Intent clarify-slot / social / no-back-reference beats format."""
        if snap.kind != "format":
            return
        if not snap.refers_to_prior:
            # Contextualizer contract: format ALWAYS transforms prior content, so it
            # must report refers_to_prior=true. A format label without that flag is an
            # inconsistent (or stale) classification; answering it from ``prior_context``
            # replays the previous turn. Fail safe: treat the ask as self-contained.
            snap.kind = "new_topic"
            return
        if snap.raw_task == "social_conversation":
            snap.kind = "new_topic"
            snap.refers_to_prior = False
            return
        if snap.choice_slot_filled:
            return
        if snap.raw_task != "clarification_needed":
            return
        active_slot = snap.requires_user_choice or snap.underspec in {"open_text", "discrete_choice"}
        if not active_slot:
            return
        snap.kind = "clarify"
        snap.refers_to_prior = False

    @classmethod
    def _try_resolve_format(
        cls,
        *,
        snap: _ResolveSnapshot,
        assistant_prior: str | None,
        dialog: DialogTurnWindow | None,
    ) -> EffectiveRoutingIntent | None:
        if snap.kind != "format":
            return None
        route = TransformPolicy.decide_format_route(transformation=snap.transformation)
        if route.format_only:
            task_kind: TaskKind = "response_formatting"
            caps = TransformPolicy.merge_capability(("format",), snap.transformation)
            route_label = "response_formatting"
        else:
            # expand/shorten/rewrite: content change over prior — Researcher reason_only.
            task_kind = "knowledge_request"
            caps = TransformPolicy.merge_capability(snap.caps, snap.transformation)
            route_label = f"knowledge_request({route.reason})"
        if assistant_prior is not None:
            prior = cls.resolve_worker_prior(
                assistant_prior=assistant_prior,
                dialog=dialog,
                continuation_kind=snap.kind,
                trust_prior_for_workers=True,
            )
            source = cls._prior_source_label(prior=prior, assistant_prior=assistant_prior)
            return cls._finalize(
                task_kind=task_kind,
                requires_mcp=False,
                requires_user_choice=snap.requires_user_choice,
                underspec=snap.underspec,
                caps=caps,
                continuation_kind=snap.kind,
                prior_context=prior,
                trust_prior_for_workers=True,
                reasoning=(f"continuity=format→{route_label}; prior={source}; intent was {snap.raw_task}"),
                confidence=snap.confidence,
                grounding=snap.grounding,
                grounding_reason=snap.grounding_reason,
                transformation=snap.transformation,
                response_shape=snap.response_shape,
                file_reference=snap.file_reference,
            )
        user_prior = cls.prior_user_content(dialog)
        if user_prior is None:
            return None
        return cls._finalize(
            task_kind=task_kind,
            requires_mcp=False,
            requires_user_choice=snap.requires_user_choice,
            underspec=snap.underspec,
            caps=caps,
            continuation_kind=snap.kind,
            prior_context=user_prior,
            trust_prior_for_workers=True,
            reasoning=(f"continuity=format→{route_label}; prior=user_payload; intent was {snap.raw_task}"),
            confidence=snap.confidence,
            grounding=snap.grounding,
            grounding_reason=snap.grounding_reason,
            transformation=snap.transformation,
            response_shape=snap.response_shape,
            file_reference=snap.file_reference,
        )

    @classmethod
    def _try_resolve_answer(
        cls,
        *,
        snap: _ResolveSnapshot,
        assistant_prior: str | None,
        dialog: DialogTurnWindow | None,
        recovery_label: str | None,
    ) -> EffectiveRoutingIntent | None:
        # Answer continuity: enrich with prior; correct only history-blind false clarify.
        # Do NOT remapa social / capability / tool / workflow → knowledge_request.
        # (False social on real asks is Intent's job — Continuity cannot tell «как дела»
        # from «какой контекст» without phrase lists, 055.)
        # Do NOT remapa exclusive-choice menus into knowledge_request (unless slot filled).
        has_resolvable_prior = assistant_prior is not None or cls.prior_user_content(dialog, min_chars=1) is not None
        if not (snap.kind == "answer" and snap.refers_to_prior and has_resolvable_prior):
            return None
        task_kind, effective_caps, reasoning = _map_answer_task(
            snap=snap,
            recovery_label=recovery_label,
        )
        # Closed choice slot is self-contained in rewritten_query. Feeding the prior
        # exclusive menu + sticky PDF made workers re-ask «какой вариант?» (055).
        if snap.choice_slot_filled:
            return cls._finalize(
                task_kind=task_kind,
                requires_mcp=snap.requires_mcp,
                requires_user_choice=snap.requires_user_choice,
                underspec=snap.underspec,
                caps=effective_caps,
                continuation_kind=snap.kind,
                prior_context=None,
                trust_prior_for_workers=False,
                force_suppress_hitl=True,
                reasoning=f"{reasoning}; prior=none (choice_slot_filled)",
                confidence=snap.confidence,
                grounding=snap.grounding,
                grounding_reason=snap.grounding_reason,
                transformation=snap.transformation,
                response_shape=snap.response_shape,
                file_reference=snap.file_reference,
            )
        prior = cls.resolve_worker_prior(
            assistant_prior=assistant_prior,
            dialog=dialog,
            continuation_kind=snap.kind,
            trust_prior_for_workers=True,
        )
        source = cls._prior_source_label(prior=prior, assistant_prior=assistant_prior)
        return cls._finalize(
            task_kind=task_kind,
            requires_mcp=snap.requires_mcp,
            requires_user_choice=snap.requires_user_choice,
            underspec=snap.underspec,
            caps=effective_caps,
            continuation_kind=snap.kind,
            prior_context=prior,
            trust_prior_for_workers=True,
            reasoning=f"{reasoning}; prior={source}",
            confidence=snap.confidence,
            grounding=snap.grounding,
            grounding_reason=snap.grounding_reason,
            transformation=snap.transformation,
            response_shape=snap.response_shape,
            file_reference=snap.file_reference,
        )


@dataclass
class _ResolveSnapshot:
    """Mutable working set for ContinuityPolicy.resolve (keeps resolve() shallow)."""

    kind: ContinuationKind
    refers_to_prior: bool
    raw_task: TaskKind
    requires_mcp: bool
    requires_user_choice: bool
    underspec: UnderspecificationKind
    caps: tuple[str, ...]
    grounding: GroundingMode
    grounding_reason: str
    transformation: TransformationKind
    response_shape: ResponseShape
    file_reference: FileReferenceKind
    attachment_scope: AttachmentScope
    attachment_focus: AttachmentFocus
    intent_reasoning: str
    confidence: float
    choice_slot_filled: bool
    ctx_confidence: float

    @classmethod
    def from_inputs(
        cls,
        *,
        contextualizer: ContextualizerOutput | None,
        raw_intent: IntentClassifierOutput | None,
    ) -> _ResolveSnapshot:
        return cls(
            kind=contextualizer.continuation_kind if contextualizer is not None else "new_topic",
            refers_to_prior=bool(contextualizer.refers_to_prior) if contextualizer is not None else False,
            raw_task=raw_intent.task_kind if raw_intent is not None else "clarification_needed",
            requires_mcp=raw_intent.requires_mcp if raw_intent is not None else False,
            requires_user_choice=bool(raw_intent.requires_user_choice) if raw_intent is not None else False,
            underspec=raw_intent.underspecification_kind if raw_intent is not None else "none",
            caps=raw_intent.candidate_capabilities if raw_intent is not None else (),
            grounding=raw_intent.grounding if raw_intent is not None else GROUNDING_DEFAULT,
            grounding_reason=raw_intent.grounding_reason if raw_intent is not None else "",
            transformation=(
                TransformPolicy.coerce(raw_intent.transformation) if raw_intent is not None else TRANSFORMATION_DEFAULT
            ),
            response_shape=(raw_intent.response_shape if raw_intent is not None else RESPONSE_SHAPE_DEFAULT),
            file_reference=raw_intent.file_reference if raw_intent is not None else FILE_REFERENCE_DEFAULT,
            attachment_scope=(raw_intent.attachment_scope if raw_intent is not None else ATTACHMENT_SCOPE_DEFAULT),
            attachment_focus=(raw_intent.attachment_focus if raw_intent is not None else ATTACHMENT_FOCUS_DEFAULT),
            intent_reasoning=raw_intent.reasoning if raw_intent is not None else "no intent",
            confidence=float(raw_intent.confidence) if raw_intent is not None else 1.0,
            choice_slot_filled=bool(contextualizer.choice_slot_filled) if contextualizer is not None else False,
            ctx_confidence=float(contextualizer.confidence) if contextualizer is not None else 1.0,
        )


def _map_answer_task(
    *,
    snap: _ResolveSnapshot,
    recovery_label: str | None,
) -> tuple[TaskKind, tuple[str, ...], str]:
    if snap.choice_slot_filled and snap.raw_task == "clarification_needed":
        caps = tuple(c for c in snap.caps if c != "user_choice") or ("summarize",)
        reasoning = f"continuity=answer; HITL choice slot filled → knowledge_request; {snap.intent_reasoning}"
        return "knowledge_request", caps, reasoning
    if snap.raw_task == "clarification_needed" and not snap.requires_user_choice and snap.underspec != "discrete_choice":
        caps = snap.caps or ("summarize",)
        if recovery_label is not None:
            reasoning = f"continuity=answer; {recovery_label} → knowledge_request; {snap.intent_reasoning}"
        else:
            reasoning = f"continuity=answer; corrected history-blind clarify → knowledge_request; {snap.intent_reasoning}"
        return "knowledge_request", caps, reasoning
    if recovery_label is not None:
        reasoning = f"continuity=answer; {recovery_label}; trust intent task_kind={snap.raw_task}; {snap.intent_reasoning}"
    else:
        reasoning = f"continuity=answer; trust intent task_kind={snap.raw_task}; {snap.intent_reasoning}"
    return snap.raw_task, snap.caps, reasoning
