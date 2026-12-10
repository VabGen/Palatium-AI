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
from palatium_ai.domain.policies.answer_source import information_need_for
from palatium_ai.domain.policies.clarification import CLARIFY_MIN_CONFIDENCE, ClarificationGatePolicy
from palatium_ai.domain.policies.copy_template import contains_any_template
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy
from palatium_ai.domain.policies.identity_org_session import IdentityOrgSessionPolicy
from palatium_ai.domain.policies.rewrite_coverage import RewriteCoveragePolicy
from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import (
    ANSWER_SOURCE_DEFAULT,
    ATTACHMENT_FOCUS_DEFAULT,
    ATTACHMENT_SCOPE_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    GROUNDING_DEFAULT,
    IDENTITY_ASK_AXIS_DEFAULT,
    RESPONSE_SHAPE_DEFAULT,
    SUBSTANTIVE_USER_PAYLOAD_CHARS,
    TRANSFORMATION_DEFAULT,
    AnswerSource,
    AttachmentFocus,
    AttachmentScope,
    ContinuationKind,
    FileReferenceKind,
    GroundingMode,
    IdentityAskAxis,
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
ATTACHMENT_EVIDENCE_CAPS: frozenset[str] = frozenset({"draft", "summarize"})


def _prior_is_org_slot_question(prior: str | None) -> bool:
    """True when the prior assistant turn is the shipped ``user.org`` slot ask."""
    if not (prior or "").strip():
        return False
    from palatium_ai.domain.memory.profile_slots import slot_question_templates

    return contains_any_template(prior or "", slot_question_templates("user.org"))


#: Explicit «keep going» asks — never independence when dialog has an assistant turn.
_CONTINUE_ASK_FORMS: frozenset[str] = frozenset(
    {
        "продолжай",
        "продолжи",
        "продолжить",
        "продолжение",
        "дальше",
        "далее",
        "ещё",
        "еще",
        "continue",
        "go on",
        "keep going",
        "keep on",
    }
)
#: Residual continue shells that keep an open user_goal (P3) — not a new topic.
_GOAL_CONTINUE_PHRASES: frozenset[str] = frozenset(
    {
        "а что по остальному",
        "что по остальному",
        "что ещё",
        "что еще",
        "а ещё",
        "а еще",
        "и дальше",
        "и далее",
    }
)
#: Cap for a server-filled prior excerpt (matches Contextualizer parse budget).
_GROUNDED_EXCERPT_MAX_CHARS = 1500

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
#: ``EffectiveRoutingIntent.reasoning`` is a 2000-char field; every ``; marker`` Continuity
#: appends must fit inside it (the classifier's own reasoning carries no cap).
_REASONING_CAP = 2000


def _reasoned(prefix: str, marker: str) -> str:
    """Append a route marker to a diagnostic string without overflowing the field.

    The marker is the reason the route was taken, so it is the part that must survive:
    the prefix is what gets trimmed (``[:2000]`` on the whole string would cut the
    explanation instead). P8 d13_contacts lost the entire turn to
    ``reasoning: String should have at most 2000 characters``.
    """
    room = _REASONING_CAP - len(marker)
    return f"{(prefix or '')[:room].rstrip()}{marker}"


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
    #: Plurality over thread uploads (auto/all/single). Continuity may promote
    #: ``all`` for living multi-file compare; Researcher plural MinIO read keys off this.
    attachment_scope: AttachmentScope = ATTACHMENT_SCOPE_DEFAULT
    #: Which world supplies the answer (ADR 0032 / SPEC-008). Continuity owns it;
    #: ``thread_file`` is allowed only when this is ``thread_attachments`` (W2).
    answer_source: AnswerSource = ANSWER_SOURCE_DEFAULT
    #: W4: medium corpus suggestion vs thread uploads → HITL source card (not Select files).
    clarify_answer_source: bool = False
    #: Closed profile-slot axis for ``identity_question`` (I8); ``none`` otherwise.
    identity_ask_axis: IdentityAskAxis = IDENTITY_ASK_AXIS_DEFAULT
    #: Broad «about me» / unlabeled identity demoted to the living path: empty → honest
    #: empty overview; non-empty → writer with verified facts only (alive 2026-12-02).
    memory_overview: bool = False
    #: «о чём я тебя спрашивал» — extractive list of user turns, no file fence (alive).
    dialog_meta_overview: bool = False
    continuation_kind: ContinuationKind = "new_topic"
    prior_context: str | None = Field(default=None, max_length=_PRIOR_CAP)
    #: Intent may set requires_review due to history-blind clarify — suppress for follow-ups.
    suppress_intent_hitl: bool = False
    trust_prior_for_workers: bool = False
    reasoning: str = Field(min_length=1, max_length=2000)

    @property
    def information_need(self) -> str:
        """P7-A4: the single decision the grounding gate and the value fast path read.

        Projected from ``answer_source`` so the two gates cannot disagree — the P7
        diagnosis measured a lexicon-driven ``classify_ask`` firing on turns whose
        resolved source was not the attachment at all.
        """
        from palatium_ai.domain.policies.answer_source import information_need_for

        return information_need_for(str(self.answer_source))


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
        # Seam 3b (owner step 4): «мой отдел» / «дай мои контакты» — вопрос о себе, а не
        # о треде. Переписывание такого хода подменяет референта (файлы прошлого хода),
        # поэтому слова пользователя сохраняются и здесь, не только в гейте
        # ``RewriteAcceptancePolicy`` (fold пути тоже проходит через этот метод).
        from palatium_ai.domain.mcp.edms_lexicon import text_asks_edms_self_profile

        if raw and text_asks_edms_self_profile(raw):
            return raw
        if not raw or not rewritten:
            return rewritten or raw
        coverage = RewriteCoveragePolicy.inspect(user_text=raw, rewritten=rewritten)
        # F3: balloon + content_dropped==0 means every ask stem survived while novel
        # mass (filename / №) failed preserves_ask — referent enrichment for
        # answer/format, not a dropped requirement. Real partial loss still has
        # content_dropped > 0.
        if coverage.requirement_dropped and (coverage.content_dropped > 0 or continuation_kind not in {"answer", "format"}):
            return raw
        if continuation_kind == "new_topic" and coverage.ballooned:
            return raw
        # Short elliptical expand/detail: a ballooned / high-content_added rewrite
        # often invents clauses the user never spoke («обычно содержатся…»). Keep
        # the raw ask unless nodes already folded ``prior_file_ask + raw`` into
        # rewritten (raw is then a substring of the folded ask).
        if continuation_kind in {"format", "answer"} and 0 < len(raw) < SUBSTANTIVE_USER_PAYLOAD_CHARS:
            if coverage.inventing_enrichment and raw not in rewritten:
                return raw
            # F3: balloon alone with surviving ask stems is filename enrichment;
            # inventing_enrichment already caught hedge mass above.
            if coverage.ballooned and coverage.content_dropped > 0 and raw not in rewritten:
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
    def is_explicit_continue_ask(cls, user_text: str | None) -> bool:
        """True when the ask is only «продолжай» / «continue» (no new topic of its own)."""
        _ = cls
        raw = " ".join((user_text or "").casefold().split())
        if not raw:
            return False
        if raw in _CONTINUE_ASK_FORMS or raw in _GOAL_CONTINUE_PHRASES:
            return True
        if "остальн" in raw and len(raw) < 40:
            return True
        # «продолжай, пожалуйста» / «ну продолжай» — short shell around a continue form.
        tokens = [token.strip(".,;:!?…") for token in raw.split() if token.strip(".,;:!?…")]
        if not tokens or len(tokens) > 5:
            return False
        fillers = {"пожалуйста", "please", "ну", "да", "ok", "ок", "а", "и"}
        core = [token for token in tokens if token not in fillers]
        return len(core) == 1 and core[0] in _CONTINUE_ASK_FORMS

    @classmethod
    def ensure_grounded_excerpt(
        cls,
        contextualizer: ContextualizerOutput | None,
        dialog: DialogTurnWindow | None,
        *,
        require_prior: bool,
    ) -> ContextualizerOutput | None:
        """Fill or replace ``prior_assistant_excerpt`` with a dialog-grounded quote.

        When ``require_prior`` (answer/format after Continuity, or refers_to_prior), a
        missing / ungrounded excerpt must not stay null if the window has an assistant
        turn — otherwise «продолжай» and anaphora have no material (sprint B).
        ``new_topic`` keeps a null excerpt by design.
        """
        if contextualizer is None or not require_prior:
            return contextualizer
        current = (contextualizer.prior_assistant_excerpt or "").strip()
        if current and cls.excerpt_is_grounded(current, dialog):
            return contextualizer
        filled = cls.prior_assistant_content(None, dialog)
        if not filled:
            return contextualizer
        clipped = filled[:_GROUNDED_EXCERPT_MAX_CHARS]
        if clipped == current:
            return contextualizer
        return contextualizer.model_copy(update={"prior_assistant_excerpt": clipped})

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

        Structural only (055): quoted prior excerpt, rewrite that injects prior tokens,
        or an explicit continue ask («продолжай») over an existing assistant turn.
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
        if assistant_prior and cls.is_explicit_continue_ask(user_text):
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
    def _gate_source_signal(cls, *, user_text: str, file_reference: str, answer_source: str) -> bool:
        """True when this turn points at a source (P7 owner 2026-12-06).

        One place for the signals the grounding gate may act on — all *structural*, never
        the requested lexicon:

        * the Continuity-bound storage re-read (``file_reference == "thread_file"``) — a
          referential turn over a file, resolved in code from the ask or the file-bound
          prior;
        * the already-bound file world (``answer_source == "thread_attachments"``);
        * an EDMS/corpus world resolved by an explicit cue (``answer_source ==
          "edms_corpus"``) — a document ask with an empty corpus must refuse, not
          invent a document number (N6b);
        * a filled HITL source pick (``srcsel_*``) — the person chose the world;
        * a doc-role mention in the ask («файл» / «документ» / «file» / «doc»);
        * an explicit «только по источнику» request.

        The upload-in-this-turn signal is handled by the gate itself
        (``has_attachment_context``), which returns before this point.
        """
        if file_reference == "thread_file" or answer_source in {"thread_attachments", "edms_corpus"}:
            return True
        if cls._has_answered_source_pick(user_text):
            return True
        return FileReferencePolicy.ask_engages_file_identity(user_text) or FileReferencePolicy.asks_only_from_source(user_text)

    @staticmethod
    def _has_answered_source_pick(user_text: str) -> bool:
        """True when the ask is a filled ``srcsel_*`` HITL resume (lazy: avoids a cycle)."""
        from palatium_ai.domain.hitl.source_choice import SourceChoiceCardPolicy

        return SourceChoiceCardPolicy.decision_from_resume_text(user_text) is not None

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
        answer_source: AnswerSource = ANSWER_SOURCE_DEFAULT,
        clarify_answer_source: bool = False,
        identity_ask_axis: IdentityAskAxis = IDENTITY_ASK_AXIS_DEFAULT,
        attachment_scope: AttachmentScope = ATTACHMENT_SCOPE_DEFAULT,
        clarify_underspec_default: bool = False,
        has_prior_dialog: bool = False,
        has_attachment_context: bool = False,
        has_thread_files: bool = False,
        user_text: str = "",
        force_suppress_hitl: bool = False,
        force_memory_overview: bool = False,
        session_org_id: str | None = None,
        has_sed_session: bool = False,
    ) -> EffectiveRoutingIntent:
        """Apply UserChoiceIntentPolicy (sole choice-axis owner) then build routing intent."""
        # P7-A4: what Intent *declared*, before any gate raises the floor. The clamp below
        # lowers only this value — never a ``required`` another policy set fail-closed.
        declared_grounding = grounding
        if clarify_underspec_default and underspec == "none":
            clarified: UnderspecificationKind = "discrete_choice" if requires_user_choice else "open_text"
            underspec = clarified

        prior_present = bool((prior_context or "").strip())
        # Source-card clarify is justified by thread uploads (competing worlds), even
        # when this turn has no fresh fence — do not demote as empty-thread entity ask (W4).
        gate_attachments = has_attachment_context or clarify_answer_source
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
                    identity_ask_axis=identity_ask_axis,
                    confidence=max(0.0, min(1.0, confidence)),
                    reasoning=(reasoning or "continuity")[:2000],
                )
            ),
            has_prior_dialog=has_prior_dialog or prior_present,
            has_attachment_context=gate_attachments,
            user_text=user_text,
            explicit_source_signal=cls._gate_source_signal(
                user_text=user_text,
                file_reference=file_reference,
                answer_source=answer_source,
            ),
            dialog_holds_files=has_thread_files,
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
        axis_raw: IdentityAskAxis | str | None = normalized.identity_ask_axis
        reasoning = normalized.reasoning
        axis = IdentityAskPolicy.coerce_for_task(
            task_kind=task_kind,
            identity_ask_axis=axis_raw,
        )
        living = cls._apply_living_axes(
            task_kind=task_kind,
            axis=axis,
            confidence=confidence,
            force_memory_overview=force_memory_overview,
            user_text=user_text,
            grounding=grounding,
            grounding_reason=grounding_reason,
            requires_mcp=requires_mcp,
            file_reference=file_reference,
            reasoning=reasoning,
            transformation=transformation,
            continuation_kind=continuation_kind,
            trust_prior_for_workers=trust_prior_for_workers,
            prior_context=prior_context,
            session_org_id=session_org_id,
            has_sed_session=has_sed_session,
        )
        # Living axes may clear the storage fence; never keep thread_file outside
        # thread_attachments (AnswerSourcePolicy owns the world — ADR 0032 W2).
        effective_source, effective_file, effective_requires_mcp, effective_clarify_source = cls._living_source_axes(
            living=living,
            answer_source=answer_source,
            clarify_answer_source=clarify_answer_source,
        )
        # Living identity/overview clears the fence — drop a stale plural compare scope.
        effective_scope = attachment_scope
        if effective_file != "thread_file" and effective_scope == "all":
            effective_scope = ATTACHMENT_SCOPE_DEFAULT
        # P7-A4 (owner 2026-12-06): grounding, the refusal gate and the value fast path
        # engage only when a *source* must answer the turn. ``memory_facts`` and
        # ``dialog_transcript`` are answered from stored/dialog text by template; asking a
        # worker for evidence there produced «нет подтверждений» over a question the facts
        # already answer. One projection of the source decision, never a second axis.
        effective_grounding = living.grounding
        effective_grounding_reason = living.grounding_reason
        # ``ClarificationGatePolicy`` raises an empty-thread fact ask to ``required``
        # (P7: retrieve then refuse) when Intent left it lower. A4 must not undo that
        # fail-closed raise: the source projection lowers what Intent declared, and a
        # gate that *raised* the floor owns the value (a degraded classification on
        # «привет» otherwise turned a no-call refusal into a free-form research pass).
        gate_raised_grounding = grounding == "required" and declared_grounding != "required"
        if information_need_for(effective_source) == "none" and effective_grounding != "none" and not gate_raised_grounding:
            effective_grounding_reason = (
                f"{(effective_grounding_reason or '').rstrip()}; A4 source={effective_source}→grounding none"
            )[:500]
            effective_grounding = "none"
        return EffectiveRoutingIntent(
            task_kind=living.task_kind,
            requires_mcp=effective_requires_mcp,
            requires_user_choice=normalized.requires_user_choice,
            underspecification_kind=normalized.underspecification_kind,
            candidate_capabilities=normalized.candidate_capabilities,
            grounding=effective_grounding,
            grounding_reason=effective_grounding_reason,
            transformation=(living.transformation if living.dialog_meta_overview else normalized.transformation),
            response_shape=response_shape,
            file_reference=effective_file,
            attachment_scope=effective_scope,
            answer_source=effective_source,
            clarify_answer_source=effective_clarify_source,
            identity_ask_axis=living.axis,
            memory_overview=living.memory_overview,
            dialog_meta_overview=living.dialog_meta_overview,
            continuation_kind=living.continuation_kind,
            prior_context=cls._clip_prior(living.prior_context),
            suppress_intent_hitl=suppress,
            trust_prior_for_workers=living.trust_prior_for_workers,
            # Fail-safe on the field's own limit: every builder above already appends its
            # marker through ``_reasoned`` (marker survives), but a composed prefix from a
            # recovery route must still never crash the whole turn on validation.
            reasoning=living.reasoning[:_REASONING_CAP],
        )

    @staticmethod
    def _living_source_axes(
        *,
        living: _LivingAxes,
        answer_source: AnswerSource,
        clarify_answer_source: bool,
    ) -> tuple[AnswerSource, FileReferenceKind, bool, bool]:
        """Map living clamps onto answer_source / file fence / mcp / clarify-source."""
        effective_source = answer_source
        effective_file = living.file_reference
        if effective_source != "thread_attachments" and effective_file == "thread_file":
            effective_file = FILE_REFERENCE_DEFAULT
        if living.answer_source_override is not None:
            effective_source = living.answer_source_override
        elif living.dialog_meta_overview:
            effective_source = "dialog_transcript"
        elif living.memory_overview or living.task_kind == "identity_question":
            effective_source = "memory_facts"
        effective_requires_mcp = living.requires_mcp or effective_source == "edms_corpus"
        effective_clarify_source = clarify_answer_source
        if living.dialog_meta_overview or living.memory_overview or living.task_kind == "identity_question":
            effective_clarify_source = False
        return effective_source, effective_file, effective_requires_mcp, effective_clarify_source

    @classmethod
    def _apply_sed_identity_axes(
        cls,
        *,
        task_kind: TaskKind,
        axis: IdentityAskAxis,
        memory_overview: bool,
        requires_mcp: bool,
        answer_source_override: AnswerSource | None,
        grounding: GroundingMode,
        grounding_reason: str,
        continuation_kind: ContinuationKind,
        trust_prior_for_workers: bool,
        prior_context: str | None,
        file_reference: FileReferenceKind,
        reasoning: str,
        user_text: str,
        has_sed: bool,
    ) -> tuple[
        TaskKind,
        IdentityAskAxis,
        bool,
        bool,
        AnswerSource | None,
        GroundingMode,
        str,
        ContinuationKind,
        bool,
        str | None,
        FileReferenceKind,
        str,
    ]:
        """Unanswered org-slot escape + SED self-identity / «обо мне» → edms."""
        _ = cls
        from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_self_identity

        # Roles / department / «кто я в СЭД» → get_current_user, never org slot card.
        if text_signals_edms_self_identity(user_text) and task_kind in {
            "identity_question",
            "social_conversation",
        }:
            task_kind = "knowledge_request"
            axis = "none"
            memory_overview = False
            requires_mcp = True
            answer_source_override = "edms_corpus"
            grounding = "none"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; edms self-identity→get_current_user")[:500]
            continuation_kind = "new_topic"
            trust_prior_for_workers = False
            prior_context = None
            file_reference = FILE_REFERENCE_DEFAULT
            # ``reasoning`` is the same 2000-char field the model validator enforces, and
            # the marker is appended to an Intent reasoning that carries no cap of its own
            # (``grounding_reason`` above is trimmed to its 500 the same way). The helper
            # trims the prefix so the suffix — the actual reason for this route — survives:
            # P8 d13_contacts failed validation and lost the whole turn.
            reasoning = _reasoned(reasoning, "; edms self-identity→get_current_user")
            return (
                task_kind,
                axis,
                memory_overview,
                requires_mcp,
                answer_source_override,
                grounding,
                grounding_reason,
                continuation_kind,
                trust_prior_for_workers,
                prior_context,
                file_reference,
                reasoning,
            )
        # Live SED session closes the org slot: never re-ask «в какой организации».
        if (
            has_sed
            and IdentityAskPolicy.slot(axis) == "user.org"
            and task_kind
            in {
                "identity_question",
                "social_conversation",
            }
        ):
            task_kind = "knowledge_request"
            axis = "none"
            memory_overview = False
            requires_mcp = True
            answer_source_override = "edms_corpus"
            grounding = "none"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; sed session closes user.org→edms")[:500]
            continuation_kind = "new_topic"
            trust_prior_for_workers = False
            prior_context = None
            file_reference = FILE_REFERENCE_DEFAULT
            reasoning = _reasoned(reasoning, "; sed session closes user.org→edms")
            return (
                task_kind,
                axis,
                memory_overview,
                requires_mcp,
                answer_source_override,
                grounding,
                grounding_reason,
                continuation_kind,
                trust_prior_for_workers,
                prior_context,
                file_reference,
                reasoning,
            )
        # Open org-slot question that the user did not fill → stop re-asking.
        if (
            task_kind == "identity_question"
            and IdentityAskPolicy.slot(axis) == "user.org"
            and _prior_is_org_slot_question(prior_context)
            and not IdentityOrgSessionPolicy.answered_open_org_slot(
                prior_assistant_text=prior_context,
                user_text=user_text,
            )
        ):
            task_kind = "knowledge_request"
            axis = "none"
            memory_overview = False
            if has_sed:
                requires_mcp = True
                answer_source_override = "edms_corpus"
                grounding = "none"
                grounding_reason = (f"{(grounding_reason or '').rstrip()}; unanswered org-slot→edms (sed session)")[:500]
                reasoning = _reasoned(reasoning, "; unanswered org-slot→edms (sed session)")
            else:
                reasoning = _reasoned(reasoning, "; unanswered org-slot→escape re-ask")
        # SED living overview: employee lives in СЭД, not empty memory prose.
        if memory_overview and has_sed:
            task_kind = "knowledge_request"
            axis = "none"
            memory_overview = False
            requires_mcp = True
            answer_source_override = "edms_corpus"
            grounding = "none"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; sed→edms me (living identity overview)")[:500]
            continuation_kind = "new_topic"
            trust_prior_for_workers = False
            prior_context = None
            file_reference = FILE_REFERENCE_DEFAULT
            reasoning = _reasoned(reasoning, "; sed→edms me (living identity overview)")
        return (
            task_kind,
            axis,
            memory_overview,
            requires_mcp,
            answer_source_override,
            grounding,
            grounding_reason,
            continuation_kind,
            trust_prior_for_workers,
            prior_context,
            file_reference,
            reasoning,
        )

    @classmethod
    def _apply_living_axes(
        cls,
        *,
        task_kind: TaskKind,
        axis: IdentityAskAxis,
        confidence: float,
        force_memory_overview: bool,
        user_text: str,
        grounding: GroundingMode,
        grounding_reason: str,
        requires_mcp: bool,
        file_reference: FileReferenceKind,
        reasoning: str,
        transformation: TransformationKind,
        continuation_kind: ContinuationKind,
        trust_prior_for_workers: bool,
        prior_context: str | None,
        session_org_id: str | None = None,
        has_sed_session: bool = False,
    ) -> _LivingAxes:
        """Identity demote, phatic clamp, dialog-meta, and no-file-fence for living asks."""
        memory_overview = False
        answer_source_override: AnswerSource | None = None
        has_sed = IdentityOrgSessionPolicy.session_org_id(session_org_id) is not None or has_sed_session
        # Narrow memory_lookup only for an explicit ProfileSlot + high confidence.
        # Unlabeled / low-confidence / legacy compound → living path (no canned menu).
        if task_kind == "identity_question" and not IdentityAskPolicy.admits_memory_lookup(
            task_kind=task_kind,
            identity_ask_axis=axis,
            confidence=confidence,
            user_text=user_text,
        ):
            memory_overview = IdentityAskPolicy.slot(axis) is None
            task_kind = "social_conversation"
            axis = "none"
            reasoning = _reasoned(reasoning, "; identity→living (no narrow slot lookup)")
        if force_memory_overview:
            memory_overview = True
            task_kind = "social_conversation"
            axis = "none"
        sed = cls._apply_sed_identity_axes(
            task_kind=task_kind,
            axis=axis,
            memory_overview=memory_overview,
            requires_mcp=requires_mcp,
            answer_source_override=answer_source_override,
            grounding=grounding,
            grounding_reason=grounding_reason,
            continuation_kind=continuation_kind,
            trust_prior_for_workers=trust_prior_for_workers,
            prior_context=prior_context,
            file_reference=file_reference,
            reasoning=reasoning,
            user_text=user_text,
            has_sed=has_sed,
        )
        (
            task_kind,
            axis,
            memory_overview,
            requires_mcp,
            answer_source_override,
            grounding,
            grounding_reason,
            continuation_kind,
            trust_prior_for_workers,
            prior_context,
            file_reference,
            reasoning,
        ) = sed
        # Fail-closed: Intent may tag greeting as grounding=required / thread_file.
        # Phatic social must not enter researcher retrieve (alive vicious cycle).
        if (
            task_kind == "social_conversation"
            and ContinuityPolicy._ask_is_phatic_only(user_text)
            and (grounding != "none" or requires_mcp or file_reference == "thread_file")
        ):
            grounding = "none"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; phatic social→grounding=none (no retrieve)")[:500]
            requires_mcp = False
            file_reference = FILE_REFERENCE_DEFAULT
            reasoning = _reasoned(reasoning, "; phatic social→no file retrieve")
        # Dialog-meta («о чём я тебя спрашивал»): extractive user-turn list, never a file fence.
        dialog_meta_overview = False
        from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy

        if DialogMetaPolicy.is_dialog_meta_ask(user_text):
            dialog_meta_overview = True
            task_kind = "social_conversation"
            grounding = "none"
            grounding_reason = (f"{(grounding_reason or '').rstrip()}; dialog-meta→grounding=none (user turns only)")[:500]
            requires_mcp = False
            file_reference = FILE_REFERENCE_DEFAULT
            transformation = TRANSFORMATION_DEFAULT
            continuation_kind = "new_topic"
            trust_prior_for_workers = False
            prior_context = None
            answer_source_override = None
            reasoning = _reasoned(reasoning, "; dialog-meta→extractive user asks (no fence)")
        # Identity / living overview must never keep a storage re-read (alive screenshots).
        if memory_overview or task_kind == "identity_question":
            file_reference = FILE_REFERENCE_DEFAULT
            if grounding == "required":
                grounding = "none"
                grounding_reason = (f"{(grounding_reason or '').rstrip()}; identity→no file retrieve")[:500]
            if memory_overview:
                requires_mcp = False
                continuation_kind = "new_topic"
                trust_prior_for_workers = False
                prior_context = None
                reasoning = _reasoned(reasoning, "; identity→living overview (no fence)")
        return _LivingAxes(
            task_kind=task_kind,
            axis=axis,
            grounding=grounding,
            grounding_reason=grounding_reason,
            requires_mcp=requires_mcp,
            file_reference=file_reference,
            reasoning=reasoning,
            transformation=transformation,
            continuation_kind=continuation_kind,
            trust_prior_for_workers=trust_prior_for_workers,
            prior_context=prior_context,
            memory_overview=memory_overview,
            dialog_meta_overview=dialog_meta_overview,
            answer_source_override=answer_source_override,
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
        if not asked & ATTACHMENT_EVIDENCE_CAPS:
            return grounding, grounding_reason
        reason = (
            f"{(grounding_reason or '').rstrip()}; attachment clamp→required "
            f"(attachment + {sorted(asked & ATTACHMENT_EVIDENCE_CAPS)})"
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
        has_thread_files: bool = False,
        session_org_id: str | None = None,
        has_sed_session: bool = False,
        active_goal: str | None = None,
    ) -> EffectiveRoutingIntent:
        """Сводит continuity + Intent в один EffectiveRoutingIntent.

        ``has_sed_session``: request-scoped SED bearer is bound (even when JWT
        ``org_id`` is empty). Closes living identity / org-slot loops toward edms.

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

        ``has_thread_files``: dialog (or storage) already holds at least one upload.
        Combined with a file-identity ask and refers_to_prior / format|answer, Continuity
        promotes ``thread_file`` so sticky/transform does not drop the document fence.
        Elliptical expand («а подробнее») after a prior *file-bound* user ask also
        promotes: the raw ask has no doc-role token, but the prior turn carried the
        upload / named the file (alive doc continuity). A filled HITL choice slot
        only inherits from the ask that opened the card (``slot_opening_user_was_file_bound``),
        so a joke-theme pick cannot inherit a stale upload hop.

        ``active_goal``: session-scoped ``user_goal`` (P3). When set, an explicit
        continue ask continues that goal instead of remounting expand over the last
        assistant excerpt (force-majeure drift).
        """
        snap = _ResolveSnapshot.from_inputs(contextualizer=contextualizer, raw_intent=raw_intent)
        snap.has_thread_files = bool(has_thread_files)
        snap.active_goal = (active_goal or "").strip() or None
        snap.session_org_id = IdentityOrgSessionPolicy.session_org_id(session_org_id)
        snap.has_sed_session = bool(has_sed_session)
        cls._bind_answer_source_and_file_axis(
            snap,
            thread_file_named=thread_file_named,
            has_turn_attachments=has_turn_attachments,
            user_text=user_text,
            has_thread_files=has_thread_files,
            dialog=dialog,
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
        # Plural/compare already bound to scope=all + thread_file is preserved —
        # older thread bodies still need MinIO re-read alongside this-turn fences.
        if has_turn_attachments:
            assistant_prior, recovery_label = cls._apply_attachment_turn(
                snap=snap,
                recovery_label=recovery_label,
            )

        # False Contextualizer ``format`` (PDF dump in dialog) must not override an
        # Intent clarify-slot or self-contained social ask — sticky rehydrate poison (055).
        # True format follow-ups keep Intent clarify with underspec=none / no choice.
        cls._demote_false_format(snap, dialog=dialog, user_text=user_text)

        # File-axis runs *before* elliptical-expand recovery / social→format demote.
        # Re-promote ``thread_file`` so sticky does not ``clear_pending:transform_over_prior``
        # when Contextualizer started as ``new_topic`` (holdout brief without «файл»).
        cls._promote_thread_file_for_expand(
            snap,
            has_thread_files=has_thread_files,
            has_turn_attachments=has_turn_attachments,
            dialog=dialog,
            user_text=user_text,
        )

        # P3: any continue ask with an open session goal binds to the goal (answer),
        # even when Contextualizer already said answer/format without false new_topic.
        if snap.active_goal and cls.is_explicit_continue_ask(user_text):
            snap.kind = "answer"
            snap.refers_to_prior = True
            snap.transformation = TRANSFORMATION_DEFAULT
            snap.raw_task = "knowledge_request"
            snap.goal_prior = snap.active_goal
            # Keep reading the thread file when the open goal is document-bound.
            if has_thread_files and not has_turn_attachments:
                snap.file_reference = "thread_file"
            if recovery_label is None:
                recovery_label = "continue over user_goal"

        formatted = cls._try_resolve_format(snap=snap, assistant_prior=assistant_prior, dialog=dialog)
        if formatted is not None:
            return cls._apply_general_task(snap, formatted)

        answered = cls._try_resolve_answer(
            snap=snap,
            assistant_prior=assistant_prior,
            dialog=dialog,
            recovery_label=recovery_label,
            user_text=user_text,
        )
        if answered is not None:
            return cls._apply_general_task(snap, answered)

        return cls._apply_general_task(
            snap,
            cls._finalize_untrusted_prior(
                snap=snap,
                assistant_prior=assistant_prior,
                dialog=dialog,
                has_turn_attachments=has_turn_attachments,
                user_text=user_text,
            ),
        )

    @staticmethod
    def _apply_general_task(snap: _ResolveSnapshot, intent: EffectiveRoutingIntent) -> EffectiveRoutingIntent:
        """Project an admitted general ask onto the neutral route (P7 step 3).

        The label is already code-owned (``GeneralTaskPolicy``), but the axes assembled by
        the recovery/format/living passes can still drag document work back in: a raised
        ``grounding``, a storage fence, a source card, a tool claim. The general path is
        «answered by its own payload», so those axes are rewired here in one place rather
        than at every branch above. Two guards keep it fail-closed:

        * a turn later bound to a concrete world (``thread_attachments``/``edms_corpus``) is
          *not* projected — a source that got bound outranks the neutral label;
        * a turn the recovery passes retyped as social/identity/clarify keeps its own route:
          those answers are not «general task» answers.
        """
        if not snap.general_task:
            return intent
        if intent.task_kind not in {"general_request", "knowledge_request"}:
            return intent
        if intent.answer_source in {"thread_attachments", "edms_corpus"}:
            return intent
        reason = f"{(intent.grounding_reason or '').rstrip()}; general_task → grounding none".lstrip("; ")
        return intent.model_copy(
            update={
                "task_kind": "general_request",
                "requires_mcp": False,
                "requires_user_choice": False,
                "grounding": "none",
                "grounding_reason": reason[:500],
                "file_reference": FILE_REFERENCE_DEFAULT,
                "attachment_scope": ATTACHMENT_SCOPE_DEFAULT,
                "answer_source": "knowledge_corpus",
                "clarify_answer_source": False,
            }
        )

    @staticmethod
    def prior_user_turn_was_file_bound(dialog: DialogTurnWindow | None) -> bool:
        """True when the user ask that produced the last assistant answer was file-bound.

        Structural: that user turn carried upload ids, or its text engages a doc-role
        identity. Used so elliptical follow-ups («а подробнее») inherit ``thread_file``
        without phrase lists on the short ask itself (055 / alive doc continuity).
        """
        if dialog is None or not dialog.turns:
            return False
        from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

        turns = dialog.turns
        for index in range(len(turns) - 1, -1, -1):
            if turns[index].role != "assistant":
                continue
            # Walk every preceding user turn, not only the adjacent one: after
            # «файл → таблицей → подробнее» the last pair is format-only, while the
            # upload that still owns the topic sits one hop earlier (alive chain).
            for prior in range(index - 1, -1, -1):
                if turns[prior].role != "user":
                    continue
                text = turns[prior].content.strip()
                if not text or "HITL_CHOICE_RESUME" in text:
                    continue
                if parse_turn_attachment_ids(turns[prior].payload):
                    return True
                if FileReferencePolicy.ask_engages_file_identity(text):
                    return True
            return False
        return False

    @staticmethod
    def slot_opening_user_was_file_bound(dialog: DialogTurnWindow | None) -> bool:
        """True when the user ask that opened the last assistant card was file-bound.

        Unlike ``prior_user_turn_was_file_bound``, this stops at the adjacent
        non-HITL user: a joke-theme clarify over a dialog that once held uploads
        must not inherit ``thread_file`` and mint a file card (alive HITL bleed).
        """
        if dialog is None or not dialog.turns:
            return False
        from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

        turns = dialog.turns
        for index in range(len(turns) - 1, -1, -1):
            if turns[index].role != "assistant":
                continue
            for prior in range(index - 1, -1, -1):
                if turns[prior].role != "user":
                    continue
                text = turns[prior].content.strip()
                if not text or "HITL_CHOICE_RESUME" in text:
                    continue
                if parse_turn_attachment_ids(turns[prior].payload):
                    return True
                return FileReferencePolicy.ask_engages_file_identity(text)
            return False
        return False

    @staticmethod
    def _bind_answer_source_and_file_axis(
        snap: _ResolveSnapshot,
        *,
        thread_file_named: bool,
        has_turn_attachments: bool,
        user_text: str | None,
        has_thread_files: bool,
        dialog: DialogTurnWindow | None,
    ) -> None:
        """Resolve AnswerSource first; promote ``thread_file`` only for thread_attachments (W2)."""
        from palatium_ai.domain.policies.answer_source import AnswerSourceInputs, AnswerSourcePolicy
        from palatium_ai.domain.policies.general_task import GeneralTaskInputs, GeneralTaskPolicy

        ask = (user_text or "").strip()
        prior_file_bound = (
            ContinuityPolicy.slot_opening_user_was_file_bound(dialog)
            if snap.choice_slot_filled
            else ContinuityPolicy.prior_user_turn_was_file_bound(dialog)
        )
        snap.prior_file_bound = prior_file_bound
        # P7 step 3 (owner 2026-12-07): the neutral label is derived here, in code, from
        # structural facts — never read off the prompt classifier's answer. A source signal
        # demotes a model-emitted ``general_request``; no signal promotes a neutral ask.
        general = GeneralTaskPolicy.resolve(
            GeneralTaskInputs(
                user_text=ask,
                task_kind=str(snap.raw_task),
                requires_mcp=bool(snap.requires_mcp),
                grounding=str(snap.grounding),
                capabilities=snap.caps,
                attachment_scope=str(snap.attachment_scope),
                file_reference=str(snap.file_reference),
                thread_file_named=thread_file_named,
                has_turn_attachments=has_turn_attachments,
                has_thread_files=has_thread_files,
                prior_user_file_bound=prior_file_bound,
                refers_to_prior=bool(snap.refers_to_prior),
            )
        )
        snap.general_task = general.admitted
        if general.admitted:
            snap.raw_task = "general_request"
        elif str(snap.raw_task) == "general_request":
            # Fail-closed veto: the model's label never outranks a code-owned source signal.
            snap.raw_task = "knowledge_request"
            snap.intent_reasoning = _reasoned(
                snap.intent_reasoning,
                f"; general_task veto ({general.reason}) → knowledge_request",
            )
        decision = AnswerSourcePolicy.resolve(
            AnswerSourceInputs(
                user_text=ask,
                has_turn_attachments=has_turn_attachments,
                has_thread_files=has_thread_files,
                thread_file_named=thread_file_named,
                file_reference=str(snap.file_reference),
                prior_user_file_bound=prior_file_bound,
                refers_to_prior=bool(snap.refers_to_prior),
                attachment_scope=str(snap.attachment_scope),
                edms_capability_available=True,
                task_kind=str(snap.raw_task),
                general_task=general.admitted,
            )
        )
        snap.answer_source = decision.source
        if general.reason == "edms_cue":
            # P7 step 3 acceptance (live S30/S36): an ask naming a SED object is answerable
            # only through tools. A classifier that said ``requires_mcp=false`` for «кто
            # работает в отделе закупок?» / «найди приказ 51-ОД и вложения» used to strand
            # the turn with zero calls once the general capture was removed.
            snap.requires_mcp = True
        # Medium corpus vs local uploads → clarify *source*, never Select files (W4).
        if AnswerSourcePolicy.needs_source_clarify(decision, has_thread_files=has_thread_files):
            if not snap.choice_slot_filled:
                snap.clarify_answer_source = True
                snap.requires_user_choice = True
                snap.underspec = "discrete_choice"
                snap.raw_task = "clarification_needed"
                snap.kind = "clarify"
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        snap.clarify_answer_source = False
        if decision.source != "thread_attachments":
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        ContinuityPolicy._apply_file_reference_axis(
            snap,
            thread_file_named=thread_file_named,
            has_turn_attachments=has_turn_attachments,
            user_text=user_text,
            has_thread_files=has_thread_files,
            dialog=dialog,
        )

    @staticmethod
    def _apply_file_reference_axis(
        snap: _ResolveSnapshot,
        *,
        thread_file_named: bool,
        has_turn_attachments: bool,
        user_text: str | None = None,
        has_thread_files: bool = False,
        dialog: DialogTurnWindow | None = None,
    ) -> None:
        """Promote named thread files; demote Intent-only storage re-reads without evidence.

        EDMS/corpus demotion lives in AnswerSourcePolicy + ``_bind_answer_source_and_file_axis``
        (W5 cutover — no lexicon bridge here).
        """
        ask = (user_text or "").strip()
        if ContinuityPolicy._try_promote_compare_or_named(
            snap,
            ask=ask,
            has_thread_files=has_thread_files,
            has_turn_attachments=has_turn_attachments,
            thread_file_named=thread_file_named,
        ):
            return
        # Document-analysis follow-up: thread already holds files, Continuity already
        # sees a prior-bound kind, and either the raw ask engages a file identity
        # («разбор файла») *or* the prior user turn was file-bound while this ask is
        # a short elliptical expand («а подробнее») — bind storage re-read so sticky
        # does not clear_pending:transform_over_prior (alive doc continuity).
        #
        # Filled HITL choice slots (joke themes, analysis type, …) only inherit from
        # the ask that *opened* the card — multi-hop ``prior_user_turn_was_file_bound``
        # walked past «предложи темы анекдота» to an older upload and minted a file
        # card over the theme pick (alive).
        file_bound_prior = (
            ContinuityPolicy.slot_opening_user_was_file_bound(dialog)
            if snap.choice_slot_filled
            else ContinuityPolicy.prior_user_turn_was_file_bound(dialog)
        )
        # Phatic-only («спасибо», «привет») is not a file deepen — promoting
        # thread_file here mints the multi-file HITL card over a thank-you (alive).
        # Identity / social meta («что ты знаешь обо мне», «о чем я спрашивал») must
        # not inherit the sticky fence either — expand promote runs later for true
        # file deepen tagged social→format (alive screenshots 2026-12-03).
        meta_not_file = snap.raw_task in {"identity_question", "social_conversation"}
        elliptical_over_file = (
            file_bound_prior
            and 0 < len(ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS
            and not ContinuityPolicy._ask_is_phatic_only(ask)
            and not meta_not_file
        )
        # P7-A2 (owner 2026-12-06): a thread file answers a *referential* follow-up or an
        # ask that names the file — never a bare ``kind`` label. ``kind in {"answer",
        # "format"}`` was how «сделай таблицей» / «продолжи» re-bound a contract the user
        # had stopped talking about (H-e): a transform formats the prior answer, it does
        # not re-read a file the ask did not mention.
        explicit_file = FileReferencePolicy.ask_binds_thread_storage(ask)
        if (
            has_thread_files
            and not has_turn_attachments
            and snap.file_reference != "thread_file"
            and (snap.refers_to_prior or explicit_file)
            and (explicit_file or elliptical_over_file)
        ):
            snap.file_reference = "thread_file"
            return
        if snap.file_reference != "thread_file" or has_turn_attachments:
            return
        # Intent said the ask is *not* about uploads — never keep a storage re-read
        # from a bare LLM guess (paste-text analysis with prior dialog files, 055).
        # P7-A2 (owner 2026-12-06): the absent focus axis is ``none``, so a classifier
        # that wrote ``thread_file`` on «сделай таблицей» must not outrank it. The file is
        # kept only on a typed signal in the ask itself («перечитай файл», an elliptical
        # deepen over a file-bound prior) — a model claim alone is not consent.
        referential_over_file = bool(snap.refers_to_prior) and file_bound_prior
        # Plural compare (``scope=all``) is a closed Intent plurality signal — it keeps
        # the storage re-read even without the doc-role token («договоры»).
        if snap.attachment_focus == "none" and snap.attachment_scope != "all" and not (explicit_file or referential_over_file):
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        if snap.attachment_scope not in _EXPLICIT_FILE_SCOPES:
            # Evidence-first file axis: Intent alone + auto scope cannot force a
            # storage re-read / file-choice card (living assistant — dialog first).
            snap.file_reference = FILE_REFERENCE_DEFAULT
            return
        # Plural compare (scope=all) is a closed Intent plurality signal — keep the
        # storage re-read even when the ask says «договоры» without the doc-role
        # «файл» (alive: compare → sparse retrieve → grounding refusal).
        if snap.attachment_scope == "all":
            return
        # Explicit *singular* without a named file still needs a structural
        # *thread* cue («файл договор»), not an attributive corpus probe
        # («документ с контрагентом» → EDMS).
        if not FileReferencePolicy.ask_binds_thread_storage(user_text or ""):
            snap.file_reference = FILE_REFERENCE_DEFAULT

    @staticmethod
    def _try_promote_compare_or_named(
        snap: _ResolveSnapshot,
        *,
        ask: str,
        has_thread_files: bool,
        has_turn_attachments: bool,
        thread_file_named: bool,
    ) -> bool:
        """Compare-all or singular named bind; True when the axis is settled."""
        # Living multi-file compare *before* singular named early-return: a named
        # thread file + this-turn upload are two referents — singular bind would
        # drop the upload side (alive «с файлом договор» with shape=auto).
        if ContinuityPolicy._should_promote_compare_all(
            snap,
            ask=ask,
            has_thread_files=has_thread_files,
            has_turn_attachments=has_turn_attachments,
            thread_file_named=thread_file_named,
        ):
            ContinuityPolicy._apply_compare_all_promote(snap)
            if snap.kind == "clarify":
                snap.kind = "answer"
            return True
        if not thread_file_named:
            return False
        snap.file_reference = "thread_file"
        if snap.kind == "clarify":
            # The named file IS the referent: there is nothing left to clarify, and
            # a clarification turn would never dispatch the storage read (055).
            snap.kind = "answer"
        return True

    @staticmethod
    def _should_promote_compare_all(
        snap: _ResolveSnapshot,
        *,
        ask: str,
        has_thread_files: bool,
        has_turn_attachments: bool = False,
        thread_file_named: bool = False,
    ) -> bool:
        """True when a living compare must re-read every thread upload from storage.

        Structural two-referent (this-turn upload + FileReference-named thread file)
        promotes without relying on Intent ``comparison_table`` / plural morph.
        Otherwise: thread-storage bind + ``attachment_scope=all`` /
        ``comparison_table`` / plural doc-role.
        """
        if not has_thread_files:
            return False
        # Two physical referents: fresh upload + named prior file (resolver evidence).
        if has_turn_attachments and thread_file_named:
            return True
        if not FileReferencePolicy.ask_binds_thread_storage(ask):
            return False
        if snap.attachment_scope == "all":
            return True
        if snap.response_shape == "comparison_table":
            return True
        return FileReferencePolicy.ask_targets_plural_uploads(ask)

    @staticmethod
    def _apply_compare_all_promote(snap: _ResolveSnapshot) -> None:
        """Set scope=all + thread_file so Researcher plural-reads MinIO (055)."""
        snap.attachment_scope = "all"
        snap.file_reference = "thread_file"
        snap.answer_source = "thread_attachments"

    @staticmethod
    def _promote_thread_file_for_expand(
        snap: _ResolveSnapshot,
        *,
        has_thread_files: bool,
        has_turn_attachments: bool,
        dialog: DialogTurnWindow | None,
        user_text: str | None,
    ) -> None:
        """Bind storage re-read after expand recovery when the prior turn was file-bound.

        ``_apply_file_reference_axis`` runs before elliptical-expand recovery. A
        Contextualizer ``new_topic`` (or Intent social demoted to format+expand) can
        leave ``file_reference`` unset; sticky then clears the fence. Promote here
        only for live expand over a file-bound prior — never invent a storage bind
        for chat-only ellipticals (055 / holdout third-structure continuity).
        """
        if has_turn_attachments or not has_thread_files:
            return
        if snap.answer_source != "thread_attachments":
            return
        if snap.file_reference == "thread_file":
            return
        if snap.transformation.strip() != "expand":
            return
        ask = (user_text or "").strip()
        if not (0 < len(ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS):
            return
        if ContinuityPolicy._ask_is_phatic_only(ask):
            return
        # Identity must never remount a storage fence (living overview / I8).
        if snap.raw_task == "identity_question":
            return
        # Corpus worlds already excluded via answer_source (W5 — no lexicon bridge).
        if not ContinuityPolicy.prior_user_turn_was_file_bound(dialog):
            return
        snap.file_reference = "thread_file"

    @staticmethod
    def _ask_is_phatic_only(user_text: str | None) -> bool:
        """Lazy bridge to ExtractAdmissionPolicy — avoids import cycle at module load."""
        from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

        return ExtractAdmissionPolicy.is_phatic_only(user_text or "")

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
            ask = (user_text or "").strip()
            # Elliptical expand over a file-bound prior («а подробнее»): a ballooned
            # rewrite often invents out-of-file clauses and fails rewrite_preserves_ask.
            # Demoting to new_topic would clear sticky and answer as if the file talk
            # never happened. Keep the Continuity bind; nodes prefer prior+raw as
            # effective_user_text when the rewrite ballooned (alive doc continuity).
            if (
                contextualizer is not None
                and contextualizer.continuation_kind in {"answer", "format"}
                and contextualizer.refers_to_prior
                and 0 < len(ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS
                and cls.prior_user_turn_was_file_bound(dialog)
            ):
                return cls.prior_assistant_content(contextualizer, dialog)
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
                answer_source=snap.answer_source,
                clarify_answer_source=snap.clarify_answer_source,
                identity_ask_axis=snap.identity_ask_axis,
                clarify_underspec_default=True,
                has_prior_dialog=gate_prior,
                has_attachment_context=has_turn_attachments,
                has_thread_files=snap.has_thread_files,
                user_text=gate_user,
                session_org_id=snap.session_org_id,
                has_sed_session=snap.has_sed_session,
                attachment_scope=snap.attachment_scope,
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
            answer_source=snap.answer_source,
            clarify_answer_source=snap.clarify_answer_source,
            identity_ask_axis=snap.identity_ask_axis,
            has_prior_dialog=gate_prior,
            has_attachment_context=has_turn_attachments,
            has_thread_files=snap.has_thread_files,
            user_text=gate_user,
            session_org_id=snap.session_org_id,
            has_sed_session=snap.has_sed_session,
            attachment_scope=snap.attachment_scope,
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
        recovered_false_new_topic = False
        if snap.kind == "new_topic" and cls.should_recover_false_new_topic(
            contextualizer=contextualizer,
            dialog=dialog,
            assistant_prior=assistant_prior,
            user_text=user_text,
        ):
            snap.kind = "answer"
            snap.refers_to_prior = True
            continue_label = cls._recover_continue_ask_after_false_new_topic(
                snap=snap,
                dialog=dialog,
                assistant_prior=assistant_prior,
                user_text=user_text,
                active_goal=snap.active_goal,
            )
            if continue_label is not None:
                return continue_label
            # Do not return yet when Intent already named expand/format transform —
            # fall through so ``recovered format from transformation axis`` remounts
            # format (holdout «раскрой» was sticky-cleared as new_topic→answer only).
            if snap.transformation == TRANSFORMATION_DEFAULT:
                return "recovered false new_topic"
            recovered_false_new_topic = True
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
            if recovered_false_new_topic:
                return "recovered false new_topic→format from transformation axis"
            return "recovered format from transformation axis"
        # Short follow-up after a substantive turn: Contextualizer often marks
        # answer+!refers (history-blind). Leaving trust=False cleared prior and,
        # with grounding=required, empty search_knowledge replaced a correct
        # stream with «нет данных…» while the shelf still held the files (055).
        # Long self-contained pastes stay independent (SUBSTANTIVE threshold).
        # Named / file-identity asks keep !refers so storage re-read owns the turn.
        # Profile identity asks are self-contained (I8) — binding them to prior
        # would then demote a real «как меня зовут?» into social (alive).
        if (
            snap.kind == "answer"
            and not snap.refers_to_prior
            and not snap.choice_slot_filled
            and snap.file_reference != "thread_file"
            # I8: a profile identity ask («как меня зовут?») is self-contained — binding it
            # to prior demoted it to social and the answer lost the stored fact.
            and snap.raw_task != "identity_question"
            and user_text is not None
            and 0 < len(user_text.strip()) < SUBSTANTIVE_USER_PAYLOAD_CHARS
            and bool((assistant_prior or "").strip())
            and not FileReferencePolicy.ask_engages_file_identity(user_text)
        ):
            from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy

            if DialogMetaPolicy.is_dialog_meta_ask(user_text):
                return None
            snap.refers_to_prior = True
            return "recovered short follow-up over prior"
        return cls._recover_elliptical_expand_over_file(
            snap=snap,
            dialog=dialog,
            assistant_prior=assistant_prior,
            user_text=user_text,
        )

    @classmethod
    def _recover_continue_ask_after_false_new_topic(
        cls,
        *,
        snap: _ResolveSnapshot,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
        user_text: str | None,
        active_goal: str | None = None,
    ) -> str | None:
        """«продолжай» after false new_topic — continue user_goal when present (P3).

        Without an open goal, file-bound continue still remounts expand (legacy).
        With a goal, remount as answer bound to the goal — never expand the last
        assistant excerpt alone (N4 force-majeure drift).
        """
        if not cls.is_explicit_continue_ask(user_text):
            return None
        goal = (active_goal or "").strip()
        if goal:
            snap.kind = "answer"
            snap.refers_to_prior = True
            snap.transformation = TRANSFORMATION_DEFAULT
            snap.raw_task = "knowledge_request"
            # Prefer the open goal over the last assistant prose as prior material.
            snap.goal_prior = goal
            return "recovered continue ask over user_goal"
        # Over a file-bound prior, «продолжай» is document continue — remount
        # expand instead of keeping Intent social (truncated expand + new ask).
        if cls.prior_user_turn_was_file_bound(dialog):
            remounted = cls._recover_elliptical_expand_over_file(
                snap=snap,
                dialog=dialog,
                assistant_prior=assistant_prior,
                user_text=user_text,
            )
            if remounted is not None:
                return "recovered continue ask over file"
        return "recovered continue ask"

    @classmethod
    def _recover_elliptical_expand_over_file(
        cls,
        *,
        snap: _ResolveSnapshot,
        dialog: DialogTurnWindow | None,
        assistant_prior: str | None,
        user_text: str | None,
    ) -> str | None:
        """Elliptical deepen («раскрой» / «поясни пункт 3») → format+expand+thread bind.

        Intent may already say ``expand`` while Contextualizer left ``new_topic`` —
        remount format so sticky does not ``clear_pending:new_topic``.
        """
        already_expand = snap.transformation.strip() == "expand"
        has_prior_material = bool((assistant_prior or "").strip()) or (
            already_expand and snap.kind == "new_topic" and cls.prior_user_content(dialog) is not None
        )
        ask = (user_text or "").strip()
        from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy

        # P3: continue over an open user_goal must not remount expand from assistant prose.
        if snap.active_goal and cls.is_explicit_continue_ask(user_text):
            return None
        elliptical = (
            snap.raw_task in {"social_conversation", "knowledge_request", "response_formatting"}
            and snap.kind in {"answer", "format", "new_topic"}
            and user_text is not None
            and 0 < len(ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS
            and has_prior_material
            and cls.prior_user_turn_was_file_bound(dialog)
            # Thank-you / greeting is social, not a document deepen — remounting
            # expand would sticky-rehydrate and mint the multi-file HITL card.
            and not cls._ask_is_phatic_only(ask)
            # Dialog-meta / identity must not remount expand over a file prior (alive).
            and not DialogMetaPolicy.is_dialog_meta_ask(ask)
        )
        if not elliptical:
            return None
        if snap.transformation != TRANSFORMATION_DEFAULT and not already_expand:
            return None
        if not (snap.transformation == TRANSFORMATION_DEFAULT or (already_expand and snap.kind == "new_topic")):
            return None
        snap.kind = "format"
        snap.refers_to_prior = True
        snap.transformation = "expand"
        snap.raw_task = "knowledge_request"
        return "recovered elliptical expand over file"

    @staticmethod
    def _apply_attachment_turn(
        *,
        snap: _ResolveSnapshot,
        recovery_label: str | None,
    ) -> tuple[None, str]:
        """Clear prior binding for a fenced upload turn; return (assistant_prior, label).

        Singular asks: drop ``thread_file`` — this-turn fences are the evidence.
        Plural/compare (``scope=all`` + ``thread_file`` already promoted): keep the
        bind so older thread files are still MinIO-read next to the new fence (055).
        """
        if snap.kind in {"format", "clarify"}:
            snap.kind = "answer"
        snap.refers_to_prior = False
        snap.requires_user_choice = False
        snap.underspec = "none"
        keep_plural_reread = snap.attachment_scope == "all" and snap.file_reference == "thread_file"
        if not keep_plural_reread:
            snap.file_reference = FILE_REFERENCE_DEFAULT
        snap.caps = tuple(c for c in snap.caps if c != "user_choice")
        if snap.raw_task == "clarification_needed":
            snap.raw_task = "knowledge_request"
        return None, recovery_label or "attachment turn"

    @staticmethod
    def _demote_false_format(
        snap: _ResolveSnapshot,
        *,
        dialog: DialogTurnWindow | None = None,
        user_text: str | None = None,
    ) -> None:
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
        ask = (user_text or "").strip()
        # Phatic / affirmation thanks: never remount format→expand over a file prior,
        # even when Intent mislabeled the turn as knowledge_request (alive dump).
        # Empty ask: callers that omit ``user_text`` still resolve format from rewrite —
        # do not treat the empty string as phatic (``all([])`` is True).
        if ask and ContinuityPolicy._ask_is_phatic_only(ask):
            snap.kind = "new_topic"
            snap.refers_to_prior = False
            snap.transformation = TRANSFORMATION_DEFAULT
            return
        if snap.raw_task == "social_conversation":
            # Intent often tags elliptical expand («что ещё») as social. Over a
            # file-bound prior that is still document work — keep format so sticky
            # rehydrates instead of inventing (alive). Force expand when Intent left
            # transformation=none so ExpandAnswerPolicy still gates the answer.
            if ContinuityPolicy.prior_user_turn_was_file_bound(dialog) and 0 < len(ask) < SUBSTANTIVE_USER_PAYLOAD_CHARS:
                if snap.transformation == TRANSFORMATION_DEFAULT:
                    snap.transformation = "expand"
                snap.raw_task = "knowledge_request"
                return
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
                answer_source=snap.answer_source,
                clarify_answer_source=snap.clarify_answer_source,
                identity_ask_axis=snap.identity_ask_axis,
                session_org_id=snap.session_org_id,
                has_sed_session=snap.has_sed_session,
                attachment_scope=snap.attachment_scope,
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
            answer_source=snap.answer_source,
            clarify_answer_source=snap.clarify_answer_source,
            identity_ask_axis=snap.identity_ask_axis,
            session_org_id=snap.session_org_id,
            has_sed_session=snap.has_sed_session,
            attachment_scope=snap.attachment_scope,
        )

    @classmethod
    def _try_resolve_answer(
        cls,
        *,
        snap: _ResolveSnapshot,
        assistant_prior: str | None,
        dialog: DialogTurnWindow | None,
        recovery_label: str | None,
        user_text: str | None = None,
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
        ask = (user_text or "").strip()
        # Prior-bound identity→social: false slot ask keeps dialog prior; living
        # unlabeled «about me» drops fence+trust so Scan §5 cannot sticky (alive).
        identity_origin = snap.raw_task == "identity_question"
        living_overview = identity_origin and IdentityAskPolicy.slot(snap.identity_ask_axis) is None
        file_reference = FILE_REFERENCE_DEFAULT if identity_origin else snap.file_reference
        # P3: continue over user_goal — prior is the goal, not the last assistant excerpt.
        if snap.goal_prior:
            return cls._finalize(
                task_kind=task_kind if task_kind != "social_conversation" else "knowledge_request",
                requires_mcp=snap.requires_mcp or file_reference == "thread_file",
                requires_user_choice=snap.requires_user_choice,
                underspec=snap.underspec,
                caps=effective_caps,
                continuation_kind=snap.kind,
                prior_context=cls._clip_prior(snap.goal_prior),
                trust_prior_for_workers=True,
                reasoning=f"{reasoning}; prior=user_goal",
                confidence=snap.confidence,
                grounding=snap.grounding,
                grounding_reason=snap.grounding_reason,
                transformation=TRANSFORMATION_DEFAULT,
                response_shape=snap.response_shape,
                file_reference=file_reference,
                answer_source=snap.answer_source,
                clarify_answer_source=snap.clarify_answer_source,
                identity_ask_axis=snap.identity_ask_axis,
                has_thread_files=snap.has_thread_files,
                user_text=ask,
                session_org_id=snap.session_org_id,
                has_sed_session=snap.has_sed_session,
                attachment_scope=snap.attachment_scope,
            )
        # Closed exclusive-choice / HITL pick: rewritten_query already names the value;
        # feeding the prior menu + sticky PDF re-asks «какой вариант?» (055). A spoken
        # turn keeps its prior even when the Contextualizer marks slot_filled_by_prior:
        # social synthesis has no worker draft and answers from the dialog itself.
        if snap.choice_slot_filled and task_kind != "social_conversation":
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
                file_reference=file_reference,
                answer_source=snap.answer_source,
                clarify_answer_source=snap.clarify_answer_source,
                identity_ask_axis=snap.identity_ask_axis,
                has_thread_files=snap.has_thread_files,
                user_text=ask,
                session_org_id=snap.session_org_id,
                has_sed_session=snap.has_sed_session,
                attachment_scope=snap.attachment_scope,
            )
        if living_overview:
            return cls._finalize(
                task_kind=task_kind,
                requires_mcp=False,
                requires_user_choice=snap.requires_user_choice,
                underspec=snap.underspec,
                caps=effective_caps,
                continuation_kind="new_topic",
                prior_context=None,
                trust_prior_for_workers=False,
                reasoning=f"{reasoning}; prior=none; living identity→no sticky fence",
                confidence=snap.confidence,
                grounding="none",
                grounding_reason=snap.grounding_reason,
                transformation=TRANSFORMATION_DEFAULT,
                response_shape=snap.response_shape,
                file_reference=FILE_REFERENCE_DEFAULT,
                answer_source="memory_facts",
                clarify_answer_source=False,
                identity_ask_axis="none",
                has_thread_files=snap.has_thread_files,
                user_text=ask,
                force_memory_overview=True,
                session_org_id=snap.session_org_id,
                has_sed_session=snap.has_sed_session,
                attachment_scope=snap.attachment_scope,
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
            reasoning=(
                f"{reasoning}; prior={source}; identity→no file fence" if identity_origin else f"{reasoning}; prior={source}"
            ),
            confidence=snap.confidence,
            grounding=snap.grounding,
            grounding_reason=snap.grounding_reason,
            transformation=snap.transformation,
            response_shape=snap.response_shape,
            file_reference=file_reference,
            answer_source=snap.answer_source,
            clarify_answer_source=snap.clarify_answer_source,
            identity_ask_axis=snap.identity_ask_axis,
            has_thread_files=snap.has_thread_files,
            user_text=ask,
            session_org_id=snap.session_org_id,
            has_sed_session=snap.has_sed_session,
            attachment_scope=snap.attachment_scope,
        )


@dataclass(frozen=True)
class _LivingAxes:
    """Post-normalize living/identity/dialog-meta clamps for ContinuityPolicy._finalize."""

    task_kind: TaskKind
    axis: IdentityAskAxis
    grounding: GroundingMode
    grounding_reason: str
    requires_mcp: bool
    file_reference: FileReferenceKind
    reasoning: str
    transformation: TransformationKind
    continuation_kind: ContinuationKind
    trust_prior_for_workers: bool
    prior_context: str | None
    memory_overview: bool
    dialog_meta_overview: bool
    answer_source_override: AnswerSource | None = None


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
    answer_source: AnswerSource
    clarify_answer_source: bool
    identity_ask_axis: IdentityAskAxis
    attachment_scope: AttachmentScope
    attachment_focus: AttachmentFocus
    intent_reasoning: str
    confidence: float
    choice_slot_filled: bool
    ctx_confidence: float
    session_org_id: str | None = None
    has_sed_session: bool = False
    #: Open session user_goal (P3) — continue asks bind to this, not assistant expand.
    active_goal: str | None = None
    #: When continue remounts over user_goal, use this as worker prior instead of assistant prose.
    goal_prior: str | None = None
    #: The dialog (or storage) already holds at least one upload — the grounding gate
    #: needs it to tell «a file merely sits in the thread» from «nothing could answer».
    has_thread_files: bool = False
    #: The user ask that produced the last assistant answer was file-bound — one of the
    #: signals that can refuse a neutral label for a referential fragment.
    prior_file_bound: bool = False
    #: P7 step 3: ``GeneralTaskPolicy`` admitted this turn (code-derived label). The routing
    #: projection below rewrites the axes to the general path — grounding none, no file
    #: fence, no source card, no tool — whatever the classifier said.
    general_task: bool = False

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
            answer_source=ANSWER_SOURCE_DEFAULT,
            clarify_answer_source=False,
            identity_ask_axis=(raw_intent.identity_ask_axis if raw_intent is not None else IDENTITY_ASK_AXIS_DEFAULT),
            attachment_scope=(raw_intent.attachment_scope if raw_intent is not None else ATTACHMENT_SCOPE_DEFAULT),
            attachment_focus=(raw_intent.attachment_focus if raw_intent is not None else ATTACHMENT_FOCUS_DEFAULT),
            intent_reasoning=raw_intent.reasoning if raw_intent is not None else "no intent",
            confidence=float(raw_intent.confidence) if raw_intent is not None else 1.0,
            choice_slot_filled=bool(contextualizer.choice_slot_filled) if contextualizer is not None else False,
            ctx_confidence=float(contextualizer.confidence) if contextualizer is not None else 1.0,
            session_org_id=None,
            has_sed_session=False,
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
    # Prior-bound Continuity answer path is dialog evidence, not a profile card.
    # A false identity_question over a shared-activity move restated the stored
    # name and abandoned the game (alive 2026-12-01). Real identity asks stay on
    # Intent when Contextualizer leaves them unbound (!refers / new_topic).
    if snap.raw_task == "identity_question":
        label = recovery_label or "prior-bound answer"
        reasoning = (
            f"continuity=answer; {label} → social_conversation (identity card is not prior-bound); {snap.intent_reasoning}"
        )
        return "social_conversation", (), reasoning
    if recovery_label is not None:
        reasoning = f"continuity=answer; {recovery_label}; trust intent task_kind={snap.raw_task}; {snap.intent_reasoning}"
    else:
        reasoning = f"continuity=answer; trust intent task_kind={snap.raw_task}; {snap.intent_reasoning}"
    return snap.raw_task, snap.caps, reasoning
