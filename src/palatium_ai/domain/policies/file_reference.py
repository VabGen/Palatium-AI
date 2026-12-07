# src/palatium_ai/domain/policies/file_reference.py

"""Deterministic resolution of a thread-bound file reference (055, 070).

When the user asks to re-read a file that was uploaded earlier in the dialog
(«взять из БД и ещё раз прочитать»), the *identity* of that file must be resolved
in code — never by the LLM. The model can name a file, but it cannot be trusted to
choose one: picking the wrong document is exactly the cross-file bleed the P0 fence
contracts forbid (``AttachmentStickinessPolicy``).

The policy is pure: it receives already owner/thread-scoped candidates and returns a
closed-vocabulary outcome. ``ambiguous`` / ``no_match`` are refusals, not best-effort
guesses (020 fail-closed).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from palatium_ai.domain.attachments.policies import supported_document_extensions
from palatium_ai.domain.policies.types import (
    RESPONSE_SHAPE_DEFAULT,
    VERBATIM_EXTRACTION_CAPABILITY,
    ResponseShape,
)

#: Explicit answer forms that require synthesis over a document — never seal OCR.
#: ``prose`` / ``auto`` stay seal-eligible when Intent tagged verbatim_extraction.
_SYNTHESIS_RESPONSE_SHAPES: Final[frozenset[str]] = frozenset(
    {
        "document_analysis",
        "plan",
        "comparison_table",
        "inventory",
    }
)

#: Outcome of one reference resolution attempt.
FileReferenceStatus = Literal["resolved", "ambiguous", "no_candidates", "no_match"]

# A name shorter than this (after stripping the extension) matches too much text to
# be evidence that the user meant *that* file ("a.pdf", "1.docx").
_MIN_NAME_MATCH_CHARS = 3
_HINT_SCAN_CHARS = 20_000
# A multi-word name fragment ("кодекс корпоративной этики") is evidence only when it
# is a real title run: several substantive words, not a generic phrase.
_MIN_NAME_RUN_WORDS = 2
_MIN_NAME_RUN_WORD_CHARS = 3
_MIN_NAME_RUN_CHARS = 10
#: Digit-bearing runs ("скан"+"2") are short but uniquely identify siblings.
_MIN_NAME_RUN_CHARS_WITH_DIGIT = 4
# A refusal never becomes a wall of names.
_MAX_LISTED_NAMES = 5
#: Resolution reasons that mean "the ask named this file" (not a default pick).
_NAMED_REFERENCE_REASONS = frozenset({"name_in_turn_text", "explicit_filename", "content_in_turn_text"})
#: Min length of a topical token used for content-preview matching (OCR / derived text).
_MIN_CONTENT_TOKEN_CHARS = 3
#: A lone topical token must be longer (avoids «чай» / «суд» false hits).
_MIN_SINGLE_CONTENT_TOKEN_CHARS = 5
#: Combined topical probe length floor when several short tokens remain («иван»+«чай»).
_MIN_CONTENT_PROBE_CHARS = 7
#: Cap on derived/OCR preview kept on a candidate (065 budget; identity only).
_MAX_SEARCH_TEXT_CHARS = 4_000
#: Seconds per day for the recency tie-break (no dependency on a date library).
_SECONDS_PER_DAY = 86_400.0
#: Punctuation stripped from a word before it is read as a document name.
_TOKEN_TRIM = ".,;:!?()[]{}«»\"'"  # noqa: S105 — punctuation set, not a credential (017)
#: Closed morphological set of the *document-role* noun (ru/en). When the user
#: omits the space after it («файлаобращение», «fileappeal»), the stem still
#: counts as a named reference. Not an open phrase list — only the role word that
#: structurally introduces a file title (055). Longest-first so ``файлами`` wins
#: over ``файл``.
_DOC_ROLE_PREFIXES: Final[tuple[str, ...]] = tuple(
    sorted(
        {
            "файл",
            "файла",
            "файлу",
            "файлом",
            "файле",
            "файлы",
            "файлов",
            "файлам",
            "файлами",
            "файлах",
            "документ",
            "документа",
            "документу",
            "документом",
            "документе",
            "документы",
            "документов",
            "документам",
            "документами",
            "документах",
            "file",
            "files",
            "document",
            "documents",
            "doc",
            "docs",
        },
        key=len,
        reverse=True,
    )
)
_DOC_ROLE_TOKENS: Final[frozenset[str]] = frozenset(_DOC_ROLE_PREFIXES)
#: Plural doc-role forms — Continuity ``attachment_scope=all`` for thread compare.
_PLURAL_DOC_ROLE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "файлы",
        "файлов",
        "файлам",
        "файлами",
        "файлах",
        "документы",
        "документов",
        "документам",
        "документами",
        "документах",
        "files",
        "documents",
        "docs",
    }
)
#: Dual/plural numerals that co-occur with a doc-role («оба файла», «both files»).
_PLURAL_FILE_NUMERALS: Final[frozenset[str]] = frozenset({"оба", "обе", "both", "two"})
#: Closed set of *name-pointer* words («с названием 3», «by name 3»). Structural
#: introducers of a filename token — not an open phrase list (055).
_NAME_POINTER_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "название",
        "названия",
        "названию",
        "названием",
        "названии",
        "названиями",
        "имя",
        "имени",
        "именем",
        "name",
        "named",
        "filename",
        "dbname",
        "бд",
        "базе",
        "базы",
        "базу",
        "storage",
        "minio",
    }
)
#: Max alphabetic junk after a doc-role stem in a typo token («файлет» → файл+ет).
_DOC_ROLE_TYPO_SUFFIX_MAX = 2
#: Closed function-word set stripped from topical content probes (not an open
#: phrase list — structural stopwords so «про»/«about» never become the match key).
_CONTENT_STOP_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "про",
        "для",
        "по",
        "на",
        "из",
        "от",
        "до",
        "за",
        "под",
        "над",
        "при",
        "без",
        "что",
        "как",
        "там",
        "это",
        "эта",
        "этот",
        "эти",
        "был",
        "была",
        "было",
        "были",
        "мы",
        "вы",
        "они",
        "он",
        "она",
        "мне",
        "нас",
        "вас",
        "или",
        "еще",
        "ещё",
        "то",
        "же",
        "ли",
        "бы",
        "не",
        "ни",
        "и",
        "about",
        "with",
        "from",
        "this",
        "that",
        "the",
        "and",
        "for",
        "into",
        "over",
    }
)
#: Bridges that mark a *corpus attribute* NP after a doc-role («документ с/про/о X»).
#: Deliberately narrower than ``_CONTENT_STOP_TOKENS``: «файлы и дай сравнение»
#: must stay a thread-upload ask, not EDMS/knowledge (alive «Знания» chrome).
_ATTRIBUTIVE_BRIDGE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "с",
        "со",
        "про",
        "о",
        "об",
        "обо",
        "about",
        "with",
    }
)
#: Document-*type* nouns (EN). They are not the generic role word («документ» /
#: ``file``): the role word *always* introduces a document, while a type noun names a
#: class that can be discussed in the abstract. «show me the contract with Romashka»
#: points at one document; «tell me about lease contracts in general» does not, and must
#: stay on the neutral route (owner condition 3). The determiner is what separates them.
_DOC_TYPE_NOUNS: Final[frozenset[str]] = frozenset(
    {
        "contract",
        "contracts",
        "agreement",
        "agreements",
        "invoice",
        "invoices",
        "statement",
        "statements",
        "memo",
        "memos",
        "letter",
        "letters",
        "act",
        "acts",
    }
)
#: Determinatives that bind a type noun to *one* document («the contract», «наш договор»).
_DOCUMENT_DETERMINERS: Final[frozenset[str]] = frozenset(
    {
        "the",
        "this",
        "that",
        "these",
        "those",
        "our",
        "my",
        "your",
        "its",
        "their",
        "his",
        "her",
    }
)
#: Explicit-evidence adverbs (P7 owner 2026-12-06). Closed set: a request to answer
#: strictly from a source is a *source signal*, so an empty retrieval refuses instead
#: of answering from the model's own knowledge.
_EXCLUSIVITY_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "только",
        "строго",
        "лишь",
        "исключительно",
        "only",
        "strictly",
        "exclusively",
    }
)
#: Generic source nouns. The doc-role set (``файл`` / ``документ`` / ``file`` / ``doc``)
#: already covers the file worlds; this one covers «по источнику» / «from the source».
_SOURCE_NOUN_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "источник",
        "источника",
        "источнику",
        "источником",
        "источнике",
        "источники",
        "источников",
        "source",
        "sources",
    }
)


class FileRefCandidate(BaseModel):
    """One owner/thread-scoped attachment a reference may point at."""

    model_config = {"frozen": True}

    attachment_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    #: Optional derived/OCR preview for topical asks («файл про иван-чай») when the
    #: filename itself does not carry the topic. Empty = name-only matching.
    search_text: str = Field(default="", max_length=_MAX_SEARCH_TEXT_CHARS)
    #: Registry timestamp; only the ranking tie-break reads it (never identity).
    created_at: datetime | None = None


class ResolverWeights(BaseModel):
    """How strongly each independent piece of evidence speaks for *this* candidate."""

    model_config = {"frozen": True}

    #: The ask carries the candidate's full name — the only conclusive evidence.
    name_exact: float = Field(ge=0.0, le=1.0)
    #: Share of the name's substantive tokens the ask carries ("заявка" for
    #: "заявка_сведения_СЭД.docx"): suggestive, never conclusive.
    name_token_overlap: float = Field(ge=0.0, le=1.0)
    #: Share of topical ask tokens found in derived/OCR ``search_text`` (sprint E).
    #: Lexical only — same gates as ``match_content``; never hosted embeddings.
    content_overlap: float = Field(ge=0.0, le=1.0)
    #: The file is the dialog's active document — convenience, not proof (055).
    active_document: float = Field(ge=0.0, le=1.0)


class ResolverConfig(BaseModel):
    """Ranking policy for thread-file candidates (``policy.yaml`` → ``resolver``).

    Ranking never decides identity: ``status`` / ``reason`` / ``attachment_id`` still
    come from the structural rules in :meth:`FileReferencePolicy.resolve`. Scores only
    order the names on a file-choice card and feed ``score_top`` / ``score_margin``
    telemetry, so a near-tie is visible instead of looking like a confident pick.
    """

    model_config = {"frozen": True}

    weights: ResolverWeights
    #: Evidence floor for a candidate to be shown first. It never resolves an
    #: ``ambiguous`` set — the card still asks the user (055).
    match_threshold: float = Field(ge=0.0, le=1.0)
    #: Score gap under which the leader is reported as a near-tie.
    ambiguity_margin: float = Field(ge=0.0, le=1.0)
    #: Age in days at which recency reaches zero (ordering tie-break only).
    recency_decay_days: int = Field(ge=1)

    @model_validator(mode="after")
    def _convenience_never_decides(self) -> ResolverConfig:
        """Fail closed on a table that would let a default pick outrank a name (055)."""
        if self.weights.active_document >= self.match_threshold:
            msg = (
                "resolver: weights.active_document must stay below match_threshold — "
                "the active document is a convenience, not evidence that the user named it"
            )
            raise ValueError(msg)
        if self.match_threshold > self.weights.name_exact:
            msg = "resolver: match_threshold cannot exceed weights.name_exact — an exact name must always clear it"
            raise ValueError(msg)
        if self.weights.content_overlap > self.weights.name_exact:
            msg = (
                "resolver: weights.content_overlap cannot exceed weights.name_exact — "
                "OCR topical overlap must not outrank an exact filename in the ask"
            )
            raise ValueError(msg)
        if self.ambiguity_margin > self.weights.name_exact - self.weights.name_token_overlap:
            msg = (
                "resolver: ambiguity_margin cannot exceed the gap between name_exact and "
                "name_token_overlap — every exact-vs-partial pair would read as a near-tie"
            )
            raise ValueError(msg)
        return self


class CandidateScore(BaseModel):
    """One candidate's evidence breakdown (``score`` = strongest single component)."""

    model_config = {"frozen": True}

    attachment_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    #: ``max()`` of the components: two weak signals must never add up into a win.
    score: float = Field(ge=0.0, le=1.0)
    name_exact: float = Field(ge=0.0, le=1.0)
    name_overlap: float = Field(ge=0.0, le=1.0)
    content_overlap: float = Field(ge=0.0, le=1.0)
    active_document: float = Field(ge=0.0, le=1.0)
    #: ``1 - age / recency_decay_days``; tie-break only, never part of ``score``.
    recency: float = Field(ge=0.0, le=1.0)


class FileReferenceResolution(BaseModel):
    """Typed outcome; only ``resolved`` carries an id the caller may act on."""

    model_config = {"frozen": True}

    status: FileReferenceStatus
    attachment_id: UUID | None = None
    #: Every file the ask covers. Singular resolution carries one id; an explicit
    #: "all files of this dialog" ask carries the whole owner-scoped set, newest first,
    #: so the worker reads N files instead of guessing one (055).
    attachment_ids: tuple[UUID, ...] = ()
    #: User-safe display name of the resolved file (never an internal id).
    filename: str = ""
    #: User-safe display names of the thread's files, for an honest refusal message.
    #: For ``several_names_in_turn_text`` this is the *matched subset*, not every
    #: thread file (W10.1 P0.3 — card must not offer unrelated uploads).
    candidates: tuple[str, ...] = ()
    #: Filename the user asked for when resolution failed (``no_match``); empty otherwise.
    requested_name: str = ""
    reason: str = Field(min_length=1, max_length=128)


#: Ambiguity reasons whose candidates the user can answer *by picking one*.
#:
#: One closed set, owned here: the card builder must offer a choice exactly when the
#: resolver says "several referents", never on ``no_match`` / ``names_foreign_document``
#: (offering this thread's files there would invite the wrong read, 020). Keeping the
#: list next to ``resolve`` is what makes the two drift-proof: a new ambiguity reason
#: is invisible to the card unless it is added here on purpose.
AMBIGUOUS_CHOICE_REASONS: Final[frozenset[str]] = frozenset(
    {
        # Matched *subset* of names found in the ask («перечитай Скан»).
        "several_names_in_turn_text",
        # Matched *subset* by derived/OCR text («файл про иван-чай» with two topical hits).
        "several_content_matches",
        # The ask engaged no name at all: every readable thread file is a candidate.
        "several_thread_files",
        # The picked/asked name exists in several rows (re-uploads of one name).
        "explicit_filename_ambiguous",
    }
)


class FileReferencePolicy:
    """Pure resolver: candidates + turn text → resolved id or typed refusal."""

    @staticmethod
    def resolve(
        candidates: Sequence[FileRefCandidate],
        *,
        hint_text: str = "",
        filename: str = "",
        active_document_id: UUID | None = None,
        cfg: ResolverConfig | None = None,
        now: datetime | None = None,
    ) -> FileReferenceResolution:
        """Resolve the referent of a thread-file ask.

        Precedence (structural, no phrase lists):
            1. explicit ``filename`` → exact normalized name match;
            2. a file name occurring in ``hint_text``;
            3. the only thread candidate;
            otherwise ``ambiguous`` (several referents) or ``no_match``.

        ``cfg`` only *orders* the names an ``ambiguous`` outcome carries (card order,
        telemetry); it never decides which file wins (055 — identity stays structural).

        ``hint_text`` MUST be user-authored (the current ask, or previous *user*
        turns). Assistant prose is not evidence of a file reference: it names
        words like «обращение» in normal sentences, which would resolve to an
        unrelated thread file (``Обращение.docx``) and be read as if the user
        had asked for it (055/020).

        ``now`` is the clock for the recency tie-break (default: wall clock). Tests and
        replays pass a fixed instant so a card order never depends on the day the suite
        runs; it is *only* a tie-break input, never identity (055).
        """
        scoped = list(candidates)
        names = tuple(item.filename for item in scoped)
        if not scoped:
            return FileReferenceResolution(status="no_candidates", reason="thread_has_no_files")

        explicit = _resolve_explicit_filename(scoped, filename=filename, names=names)
        if explicit is not None:
            return explicit

        by_name = _resolution_from_matches(
            FileReferencePolicy.match_names(scoped, hint_text=hint_text),
            single_reason="name_in_turn_text",
            multi_reason="several_names_in_turn_text",
        )
        if by_name is not None:
            return _with_ranked_candidates(
                by_name,
                scoped,
                cfg=cfg,
                hint_text=hint_text,
                active_document_id=active_document_id,
                now=now,
            )

        # Topical ask against derived/OCR text («файл про иван-чай» → ht_1-5.webp):
        # only when the ask structurally engages a file identity (doc-role) *and*
        # previews were loaded. Bare topical follow-ups («подробнее о Управление
        # доступом») or general KB asks must not bind an older thread file whose
        # OCR happens to share tokens (cross-file bleed / false grounding, 055).
        if FileReferencePolicy.ask_engages_file_identity(hint_text):
            by_content = _resolution_from_matches(
                FileReferencePolicy.match_content(scoped, hint_text=hint_text),
                single_reason="content_in_turn_text",
                multi_reason="several_content_matches",
            )
            if by_content is not None:
                return _with_ranked_candidates(
                    by_content,
                    scoped,
                    cfg=cfg,
                    hint_text=hint_text,
                    active_document_id=active_document_id,
                    now=now,
                )

        if _names_foreign_document(scoped, hint_text=hint_text):
            # The ask named a document the dialog does not hold: reading the dialog's
            # only file would answer about the wrong document (020 fail-closed).
            foreign = _first_foreign_document_token(scoped, hint_text=hint_text)
            return FileReferenceResolution(
                status="no_match",
                candidates=names,
                requested_name=foreign,
                reason="names_foreign_document",
            )

        if len(scoped) == 1:
            return _resolved(scoped[0], reason="single_thread_file")
        # «файл заявление» when no candidate carries that stem: honest no_match —
        # never fall through to sticky active_document / several_thread_files (alive).
        absent = _doc_role_introduced_absent_stem(scoped, hint_text=hint_text)
        if absent:
            return FileReferenceResolution(
                status="no_match",
                candidates=names,
                requested_name=absent,
                reason="named_file_absent",
            )
        # Elliptical deepen («а подробнее») over the dialog's last-mentioned file:
        # sticky active_document is the referent when the ask names no other file.
        continued = _resolve_active_document_continue(
            scoped,
            hint_text=hint_text,
            active_document_id=active_document_id,
        )
        if continued is not None:
            return continued
        return FileReferenceResolution(
            status="ambiguous",
            candidates=_ranked_names(
                names,
                scoped,
                cfg=cfg,
                hint_text=hint_text,
                active_document_id=active_document_id,
                now=now,
            ),
            reason="several_thread_files",
        )

    @staticmethod
    def is_file_choice(resolution: FileReferenceResolution) -> bool:
        """True when the refusal is a *choice* the user can answer by picking a file.

        The card offers ``resolution.candidates`` as buttons; that is only honest when
        the resolver itself said "several referents" (``AMBIGUOUS_CHOICE_REASONS``).
        ``no_match`` / ``names_foreign_document`` stay fail-closed: there the ask named
        a document this thread does not hold, and a card of thread files would invite
        the wrong read (020).
        """
        return resolution.status == "ambiguous" and resolution.reason in AMBIGUOUS_CHOICE_REASONS

    @staticmethod
    def resolve_all(candidates: Sequence[FileRefCandidate]) -> FileReferenceResolution:
        """Resolve an ask that explicitly covers *every* file of the dialog.

        Called only when Intent already said the ask spans the whole set
        (``attachment_scope="all"``): the model decides plurality, code decides
        identity. No name matching happens here — «сравни оба файла» names no file,
        and comparing «эти два подхода» names none either, so a verb/numeral heuristic
        would be the wrong layer (055).
        """
        scoped = list(candidates)
        if not scoped:
            return FileReferenceResolution(status="no_candidates", reason="thread_has_no_files")
        names = tuple(item.filename for item in scoped)
        return FileReferenceResolution(
            status="resolved",
            attachment_id=scoped[0].attachment_id,
            attachment_ids=tuple(item.attachment_id for item in scoped),
            filename=_format_names(names),
            candidates=names,
            reason="all_requested",
        )

    @staticmethod
    def is_named_reference(resolution: FileReferenceResolution) -> bool:
        """True when the user *named* this exact thread file (not a default pick).

        ``single_thread_file`` is the policy's convenience fallback for a dialog with
        one document; it is not evidence that an arbitrary ask is about that file, so
        only explicit names may promote the turn to a storage re-read (055).
        """
        return resolution.status == "resolved" and resolution.reason in _NAMED_REFERENCE_REASONS

    @staticmethod
    def promotes_thread_file_reread(resolution: FileReferenceResolution) -> bool:
        """True when code evidence says this ask targets a thread file (W10.1 P0.3).

        Broader than ``is_named_reference``: a unique name still promotes, but so does
        a name that matches several thread files (card over that subset) and a named
        miss (``requested_name`` set → refusal, not knowledge search). Bare
        ``several_thread_files`` / ``single_thread_file`` stay Intent-driven so an
        unrelated ask cannot drag dialog uploads into the answer (055).
        """
        if FileReferencePolicy.is_named_reference(resolution):
            return True
        if resolution.status == "ambiguous" and resolution.reason in {
            "several_names_in_turn_text",
            "several_content_matches",
        }:
            return True
        return resolution.status == "no_match" and bool((resolution.requested_name or "").strip())

    @staticmethod
    def seals_thread_file_body(
        *,
        candidate_capabilities: tuple[str, ...],
        response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
    ) -> bool:
        """True when the OCR/extracted body *is* the user-facing answer.

        Intent tags ``verbatim_extraction`` for extract / OCR / full-text asks.
        Defense-in-depth (055): an explicit synthesis ``response_shape``
        (document_analysis / plan / comparison_table / inventory) blocks seal even
        if the capability was mistagged — otherwise recommendations dump the file.
        Shared SoT for storage re-read, this-turn fence reason_only, Formatter, Critic.
        """
        caps = {cap.strip().lower() for cap in candidate_capabilities}
        if VERBATIM_EXTRACTION_CAPABILITY not in caps:
            return False
        shape = str(response_shape or RESPONSE_SHAPE_DEFAULT).strip().casefold()
        return shape not in _SYNTHESIS_RESPONSE_SHAPES

    @staticmethod
    def refusal_message(resolution: FileReferenceResolution) -> str:
        """User-facing explanation for a non-resolved reference (020, 055).

        Lives here (next to the resolution semantics) for the same reason
        ``GroundingPolicy.required_empty_clarification`` does: one owner for the
        phrasing, unit-testable, and never assembled by the LLM. The text names the
        situation — never an internal context key, field or row id.
        """
        if resolution.status == "no_candidates":
            if resolution.reason == "thread_files_not_readable":
                return (
                    "Загруженный файл сейчас недоступен для чтения: он удалён или ещё обрабатывается. "
                    "Загрузите его заново, если нужно разобрать содержимое."
                )
            return "В этом диалоге нет загруженных файлов, которые можно прочитать. Приложите файл — и я разберу его содержимое."
        if resolution.status == "ambiguous":
            names = _format_names(resolution.candidates)
            if names:
                return f"В этом диалоге несколько файлов: {names}. Уточните, какой именно нужно перечитать."
            return "В этом диалоге несколько подходящих файлов. Уточните, какой именно нужно перечитать."
        if resolution.status == "no_match":
            names = _format_names(resolution.candidates)
            asked = " ".join((resolution.requested_name or "").split())
            if asked and names:
                return f"Файл с именем «{asked}» не найден; доступны: {names}. Назовите файл, который нужно перечитать."
            if asked:
                return f"Файл с именем «{asked}» не найден среди файлов этого диалога. Назовите его точнее или приложите файл."
            if names:
                return (
                    f"Не удалось сопоставить запрос с файлами этого диалога ({names}). Назовите файл, который нужно перечитать."
                )
            return "Не удалось найти запрошенный файл среди файлов этого диалога. Назовите его точнее."
        return ""  # pragma: no cover - resolved carries no refusal

    @staticmethod
    def match_content(
        candidates: Sequence[FileRefCandidate],
        *,
        hint_text: str,
    ) -> list[FileRefCandidate]:
        """Candidates whose derived/OCR preview best covers topical ask tokens.

        Structural (055): strip document-role / name-pointer / function words from the
        ask, keep substantive tokens, score each preview by how many probe tokens it
        contains as bounded words. A hit needs ≥2 token overlaps, or one long token
        (≥5). Ties at the best score stay ambiguous for the caller (``len == 1``).
        """
        probe = _content_probe_tokens(hint_text)
        if not probe:
            return []
        scored: list[tuple[int, FileRefCandidate]] = []
        for item in candidates:
            haystack = _normalize_text(item.search_text[:_MAX_SEARCH_TEXT_CHARS])
            if not haystack:
                continue
            hit_tokens = [token for token in probe if _occurs_as_bounded_token(haystack, token)]
            hits = len(hit_tokens)
            if hits == 0:
                continue
            long_hit = any(len(token) >= _MIN_SINGLE_CONTENT_TOKEN_CHARS for token in hit_tokens)
            if hits >= 2 or (hits == 1 and long_hit):
                scored.append((hits, item))
        if not scored:
            return []
        best = max(score for score, _ in scored)
        return [item for score, item in scored if score == best]

    @staticmethod
    def match_names(
        candidates: Sequence[FileRefCandidate],
        *,
        hint_text: str,
    ) -> list[FileRefCandidate]:
        """Candidates whose name (or name-shaped part of it) occurs in ``hint_text``.

        Structural gates, no word lists:
        * occurrences must be delimiter-bounded — a name glued into a longer word
          (``...обращением``) is not a document reference;
        * a full stem as a bounded token selects the file when it uniquely identifies
          one thread candidate (``обращение`` → ``Обращение.docx`` among others);
        * a multi-word / digit-bearing run of the name (``скан_2``, ``кодекс
          корпоративной этики``) counts when it uniquely points at one title.
        Uniqueness is enforced by the caller (``len(matched) == 1``); this method
        only collects candidates that the ask *could* name.

        Exact filename dominance (F1): when the ask carries the full name+ext of
        exactly one candidate as a bounded token, sibling stem/leading-title hits
        («договор» among ``Договор*``) must not inflate ``several_names_in_turn_text``.
        Ranking never decides identity — this is a structural gate on the ask text.
        """
        haystack = _normalize_text(hint_text[:_HINT_SCAN_CHARS])
        if not haystack:
            return []
        haystack_words = _name_words(haystack)
        # Strong evidence (full name / stem / multi-word run) outranks a shared
        # leading title token («Скан» among siblings). Otherwise a precise ask for
        # «Скан 1_Приложение.pdf» would also match «Скан 2_…» via the prefix and
        # collapse into a false ambiguous card (W10.1 P0.3).
        strong: list[FileRefCandidate] = []
        weak: list[FileRefCandidate] = []
        exact_filename: list[FileRefCandidate] = []
        for item in candidates:
            name = _normalize_name(item.filename)
            if not name:
                continue
            stem = _normalize_name(_strip_extension(item.filename))
            if _occurs_as_bounded_token(haystack, name):
                exact_filename.append(item)
            if (
                _occurs_as_bounded_token(haystack, name)
                or _stem_token_matches(haystack, stem, haystack_words=haystack_words)
                or _name_run_matches(haystack_words, stem)
            ):
                strong.append(item)
                continue
            if not _leading_title_token_matches(haystack, stem):
                continue
            # Doc-role / name-pointer before the lead («файл договор», «с названием
            # Скан») is structural evidence of a file title — promote to strong even
            # for multi-token stems. Bare lead in prose stays weak (055).
            if _leading_title_introduced_in_ask(haystack_words, stem):
                strong.append(item)
            else:
                weak.append(item)
        # One full name+ext in the ask wins over sibling stem/run hits (alive:
        # «…(файл Договор оказания услуг.docx)» amid other Договор*).
        if len(exact_filename) == 1:
            return exact_filename
        if strong:
            return strong
        # Weak leading-title hits on multi-word titles are ordinary prose
        # («подписали договор…» ≠ «Договор_оказания_услуг.docx»). With *several*
        # such siblings the old path returned them all → ``several_names_in_turn_text``
        # → Continuity promoted a file-choice card over pasted chat text (055 /
        # living assistant). Keep weak matches for short single-token stems and for
        # digit-sibling families («Скан» → card among Скан 1 / Скан 2).
        return [item for item in weak if _keep_weak_leading_title(_normalize_name(_strip_extension(item.filename)))]

    @staticmethod
    def ask_engages_file_identity(hint_text: str) -> bool:
        """True when the ask structurally points at a file identity via a doc-role.

        Closed role set only (``файл`` / ``документ`` / ``file`` / ``doc``) — not
        name-pointers: prose like «извлеки названия компаний» must not look like a
        storage re-read (055 / paste-text false card). Name-pointers still lift
        *leading-title* hits inside ``match_names``; Continuity uses this gate for
        Intent-only ``thread_file``+``single``/``all`` without code-named evidence.
        """
        haystack = _normalize_text(hint_text[:_HINT_SCAN_CHARS])
        if not haystack:
            return False
        return any(word in _DOC_ROLE_TOKENS or _token_extends_doc_role(word) for word in _name_words(haystack))

    @staticmethod
    def ask_names_specific_document_type(hint_text: str) -> bool:
        """True when the ask points at *one* typed document («the contract with X»).

        The generic role word is not enough for a document *type* noun: «contract» can be
        discussed in the abstract. A determinative left of the noun (``_DOCUMENT_DETERMINERS``)
        is the structural evidence that the user means a concrete document, so an EN EDMS
        ask («show me the contract with Romashka and its payment terms», S60) is document
        work while «tell me about lease contracts in general» stays a general ask.

        No determiner is not a signal (fail-safe: the neutral path is never taken *because*
        of this predicate) — Russian type nouns keep using ``ask_engages_file_identity``,
        whose doc-role set is «файл»/«документ».
        """
        words = _name_words(_normalize_text(hint_text[:_HINT_SCAN_CHARS]))
        for index, word in enumerate(words):
            if word not in _DOC_TYPE_NOUNS:
                continue
            if index and words[index - 1] in _DOCUMENT_DETERMINERS:
                return True
        return False

    @staticmethod
    def ask_is_attributive_document_probe(hint_text: str) -> bool:
        """True for ``документ с/про/о X`` — corpus attribute, not a local filename.

        Structural SoT: doc-role + attributive bridge (``_ATTRIBUTIVE_BRIDGE_TOKENS``:
        с/про/о/about/with) before content, and not a name-pointer. Ordinary
        conjunctions («и», «для») are not bridges — «прочитай файлы и сравни»
        binds thread storage via ``ask_binds_thread_storage``. Continuity must not
        mint ``thread_file`` for true attributive asks when uploads already exist
        (alive EDMS loop 2026-12-03).
        """
        words = _name_words(_normalize_text(hint_text[:_HINT_SCAN_CHARS]))
        if not words:
            return False
        for index, word in enumerate(words):
            if word not in _DOC_ROLE_TOKENS and not _token_extends_doc_role(word):
                continue
            for nxt in words[index + 1 :]:
                if nxt in _NAME_POINTER_TOKENS:
                    return False
                if nxt in _DOC_ROLE_TOKENS:
                    continue
                return nxt in _ATTRIBUTIVE_BRIDGE_TOKENS
        return False

    @classmethod
    def ask_binds_thread_storage(cls, hint_text: str) -> bool:
        """True when the ask targets a thread upload, not an attributive corpus probe."""
        return cls.ask_engages_file_identity(hint_text) and not cls.ask_is_attributive_document_probe(hint_text)

    @staticmethod
    def ask_targets_plural_uploads(hint_text: str) -> bool:
        """True when the ask uses a plural doc-role / dual numeral («файлы», «оба файла»).

        Closed morph set already shipped for name matching — Continuity promotes
        ``attachment_scope=all`` so MinIO re-reads every thread file (alive compare).
        """
        words = _name_words(_normalize_text(hint_text[:_HINT_SCAN_CHARS]))
        if not words:
            return False
        if any(word in _PLURAL_DOC_ROLE_TOKENS for word in words):
            return True
        if any(word in _PLURAL_FILE_NUMERALS for word in words):
            return any(word in _DOC_ROLE_TOKENS or _token_extends_doc_role(word) for word in words)
        return False

    @staticmethod
    def asks_only_from_source(hint_text: str) -> bool:
        """True for an explicit «only from the source» request (P7 owner 2026-12-06).

        Structural co-occurrence, not a phrase list: an exclusivity adverb
        (``только`` / ``строго`` / ``лишь`` / ``only`` / ``strictly``) anywhere in the ask
        plus the *source noun* (``источник`` / ``source``) — «только по источнику, без
        домыслов». The doc-role noun already covers «только по документу» via
        ``ask_engages_file_identity``; this predicate exists for the asks that name the
        source generically and therefore carry no file word at all.

        It is a *source* signal for the grounding gate: the person asked for evidence,
        so an empty retrieval is a refusal, not an invitation to answer from memory.
        """
        words = _name_words(_normalize_text(hint_text[:_HINT_SCAN_CHARS]))
        if not words:
            return False
        return any(word in _EXCLUSIVITY_TOKENS for word in words) and any(word in _SOURCE_NOUN_TOKENS for word in words)


def score_candidates(
    candidates: Sequence[FileRefCandidate],
    *,
    cfg: ResolverConfig,
    mention: str = "",
    active_document_id: UUID | None = None,
    now: datetime | None = None,
) -> tuple[CandidateScore, ...]:
    """Rank candidates by evidence strength — deterministic, no I/O, no LLM.

    ``mention`` MUST be user-authored text (the ask, or previous *user* turns): the
    same rule as ``resolve(hint_text=...)``, because a name that appears in assistant
    prose is not evidence that the user meant that file (055).

    When candidates carry ``search_text`` and the ask engages a file identity, topical
    OCR/derived overlap contributes ``content_overlap`` (sprint E) so ``score_top`` is
    not stuck at 0.0 on a content-tied card. Ranking still never decides identity.

    Ordering is ``score`` desc, then recency desc, then **registry position** — the index
    the candidate arrived in (``list_for_thread`` yields newest first). The last key makes
    the order total, so a card never reshuffles between identical turns, and a tie never
    re-alphabetises the user's list into an order the dialog never had (SPEC-002 §12 п.3).
    ``casefold`` is deliberately *not* the tie-break: it has no stable total order across
    scripts, and it silently disagrees with what the upload list shows.
    """
    moment = now or datetime.now(UTC)
    # Probe once per ask: same gates as ``match_content`` / ``ask_engages_file_identity``.
    content_probe = _content_probe_tokens(mention) if mention and FileReferencePolicy.ask_engages_file_identity(mention) else ()
    scored = [
        _score_candidate(
            candidate,
            cfg=cfg,
            mention=mention,
            active_document_id=active_document_id,
            now=moment,
            content_probe=content_probe,
        )
        for candidate in candidates
    ]
    return _ordered(scored)


def _ordered(scores: list[CandidateScore]) -> tuple[CandidateScore, ...]:
    """Sort by evidence, then recency, then the position the candidate came in.

    ``enumerate`` is what keeps the tail total: two rows can share ``score`` and
    ``recency`` (files uploaded in the same second score identically), and the registry
    index is the only key that reflects the order the user actually sees in the thread.
    """
    ranked = sorted(
        enumerate(scores),
        key=lambda item: (-item[1].score, -item[1].recency, item[0]),
    )
    return tuple(score for _, score in ranked)


def ranking_summary(scores: Sequence[CandidateScore]) -> tuple[float, float | None]:
    """``(score_top, score_margin)`` for telemetry; margin is ``None`` under two rows.

    One candidate has no margin to report — emitting ``0.0`` there would read as a tie
    in every dashboard that plots the field.
    """
    if not scores:
        return 0.0, None
    top = round(scores[0].score, 6)
    if len(scores) < 2:
        return top, None
    return top, round(top - scores[1].score, 6)


def _score_candidate(
    candidate: FileRefCandidate,
    *,
    cfg: ResolverConfig,
    mention: str,
    active_document_id: UUID | None,
    now: datetime,
    content_probe: tuple[str, ...] = (),
) -> CandidateScore:
    haystack = _normalize_text(mention[:_HINT_SCAN_CHARS])
    stem = _normalize_text(_strip_extension(candidate.filename))
    name_exact = cfg.weights.name_exact if stem and _occurs_as_bounded_token(haystack, stem) else 0.0
    name_overlap = cfg.weights.name_token_overlap * _name_token_overlap(
        candidate.filename,
        haystack_words=_name_words(haystack),
    )
    content_overlap = cfg.weights.content_overlap * _content_hit_fraction(
        candidate.search_text,
        content_probe,
    )
    active_document = (
        cfg.weights.active_document if active_document_id is not None and active_document_id == candidate.attachment_id else 0.0
    )
    return CandidateScore(
        attachment_id=candidate.attachment_id,
        filename=candidate.filename,
        score=min(1.0, max(name_exact, name_overlap, content_overlap, active_document)),
        name_exact=name_exact,
        name_overlap=name_overlap,
        content_overlap=content_overlap,
        active_document=active_document,
        recency=_recency_factor(candidate.created_at, now=now, decay_days=cfg.recency_decay_days),
    )


def _content_hit_fraction(search_text: str, content_probe: Sequence[str]) -> float:
    """Share of probe tokens found in derived/OCR text; 0 below ``match_content`` gates.

    Sprint E: without this, ``score_top`` stayed 0.0 on topical ``several_content_matches``
    cards because ranking only looked at filenames. Same structural threshold as identity
    (``≥2`` hits or one long token) so telemetry does not invent weak near-misses.
    """
    if not content_probe or not (search_text or "").strip():
        return 0.0
    haystack = _normalize_text(search_text[:_MAX_SEARCH_TEXT_CHARS])
    if not haystack:
        return 0.0
    hit_tokens = [token for token in content_probe if _occurs_as_bounded_token(haystack, token)]
    hits = len(hit_tokens)
    if hits == 0:
        return 0.0
    long_hit = any(len(token) >= _MIN_SINGLE_CONTENT_TOKEN_CHARS for token in hit_tokens)
    if not (hits >= 2 or (hits == 1 and long_hit)):
        return 0.0
    return hits / float(len(content_probe))


def _name_token_overlap(filename: str, *, haystack_words: Sequence[str]) -> float:
    """Share of the name's substantive tokens the ask carries, in ``[0, 1]``."""
    tokens = [word for word in _name_words(_strip_extension(filename)) if _run_word_is_substantive(word)]
    if not tokens:
        return 0.0
    present = sum(1 for token in tokens if token in haystack_words)
    return present / len(tokens)


def _recency_factor(created_at: datetime | None, *, now: datetime, decay_days: int) -> float:
    """Linear decay to zero at ``decay_days``; a row without a timestamp scores 0."""
    if created_at is None:
        return 0.0
    created = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)
    age_days = max(0.0, (now - created).total_seconds() / _SECONDS_PER_DAY)
    return max(0.0, min(1.0, 1.0 - age_days / float(decay_days)))


def _ranked_names(
    names: Sequence[str],
    candidates: Sequence[FileRefCandidate],
    *,
    cfg: ResolverConfig | None,
    hint_text: str,
    active_document_id: UUID | None,
    now: datetime | None = None,
) -> tuple[str, ...]:
    """Order the names a refusal/card shows; identity is already decided elsewhere."""
    if cfg is None or len(names) < 2:
        return tuple(names)
    by_name = {item.filename: item for item in candidates}
    scored = score_candidates(
        [by_name[name] for name in dict.fromkeys(names) if name in by_name],
        cfg=cfg,
        mention=hint_text,
        active_document_id=active_document_id,
        now=now,
    )
    rank = {item.filename: index for index, item in enumerate(scored)}
    return tuple(sorted(names, key=lambda name: (rank.get(name, len(rank)), name.casefold())))


def _with_ranked_candidates(
    resolution: FileReferenceResolution,
    candidates: Sequence[FileRefCandidate],
    *,
    cfg: ResolverConfig | None,
    hint_text: str,
    active_document_id: UUID | None,
    now: datetime | None = None,
) -> FileReferenceResolution:
    """Reorder an ``ambiguous`` resolution's names; any other status passes through."""
    if resolution.status != "ambiguous":
        return resolution
    ranked = _ranked_names(
        resolution.candidates,
        candidates,
        cfg=cfg,
        hint_text=hint_text,
        active_document_id=active_document_id,
        now=now,
    )
    return resolution.model_copy(update={"candidates": ranked})


def _resolved(candidate: FileRefCandidate, *, reason: str) -> FileReferenceResolution:
    return FileReferenceResolution(
        status="resolved",
        attachment_id=candidate.attachment_id,
        attachment_ids=(candidate.attachment_id,),
        filename=candidate.filename,
        candidates=(candidate.filename,),
        reason=reason,
    )


#: Closed filler/anaphora class for elliptical deepen — not topic vocabulary.
#: A new factual ask («сколько стоит лицензия») has ≥3 content tokens and stays ambiguous.
_ELLIPTICAL_FILLERS: Final[frozenset[str]] = frozenset(
    {
        "а",
        "и",
        "ну",
        "да",
        "ещё",
        "еще",
        "же",
        "то",
        "это",
        "про",
        "о",
        "об",
        "по",
        "пожалуйста",
        "please",
        "the",
        "a",
        "an",
        "more",
        "again",
    }
)
_ELLIPTICAL_MAX_CONTENT_TOKENS: Final = 2
_ELLIPTICAL_MAX_CHARS: Final = 48


def _is_elliptical_active_continue_ask(ask: str) -> bool:
    """True for short anaphoric deepen/continue — not a self-contained fact question.

    Contract: active_document alone must not decide «сколько стоит лицензия».
    Alive: «а подробнее» / «продолжай» over sticky active may continue that file.
    """
    from palatium_ai.domain.policies.continuity import ContinuityPolicy

    text = " ".join((ask or "").split())
    if not text or len(text) > _ELLIPTICAL_MAX_CHARS:
        return False
    if ContinuityPolicy.is_explicit_continue_ask(text):
        return True
    tokens = [tok for tok in _name_words(_normalize_text(text)) if tok]
    content = [tok for tok in tokens if tok not in _ELLIPTICAL_FILLERS]
    return 1 <= len(content) <= _ELLIPTICAL_MAX_CONTENT_TOKENS


def _resolve_active_document_continue(
    scoped: Sequence[FileRefCandidate],
    *,
    hint_text: str,
    active_document_id: UUID | None,
) -> FileReferenceResolution | None:
    """Resolve elliptical deepen to the sticky active file when no other name is named."""
    if active_document_id is None or len(scoped) < 2:
        return None
    ask = (hint_text or "").strip()
    if not _is_elliptical_active_continue_ask(ask):
        return None
    active = next((item for item in scoped if item.attachment_id == active_document_id), None)
    if active is None:
        return None
    named = FileReferencePolicy.match_names(scoped, hint_text=ask)
    if named and not all(item.attachment_id == active_document_id for item in named):
        return None
    if _names_foreign_document(scoped, hint_text=ask):
        return None
    return _resolved(active, reason="active_document_continue")


def last_mentioned_attachment_id(
    candidates: Sequence[FileRefCandidate],
    user_texts: Sequence[str],
) -> UUID | None:
    """Newest user turn that uniquely names one candidate — sticky «last mentioned» file.

    Scans ``user_texts`` newest-first. A turn that names several files or none is skipped.
    """
    scoped = list(candidates)
    if len(scoped) < 2:
        return scoped[0].attachment_id if len(scoped) == 1 else None
    for raw in reversed(tuple(user_texts)):
        ask = (raw or "").strip()
        if not ask:
            continue
        named = FileReferencePolicy.match_names(scoped, hint_text=ask)
        if len(named) == 1:
            return named[0].attachment_id
        by_content = (
            FileReferencePolicy.match_content(scoped, hint_text=ask) if FileReferencePolicy.ask_engages_file_identity(ask) else []
        )
        if len(by_content) == 1:
            return by_content[0].attachment_id
    return None


def _resolve_explicit_filename(
    scoped: Sequence[FileRefCandidate],
    *,
    filename: str,
    names: tuple[str, ...],
) -> FileReferenceResolution | None:
    """Step 1 of ``resolve``: exact normalized name from an explicit ``filename``."""
    requested = _normalize_name(filename)
    if not requested:
        return None
    exact = [item for item in scoped if _normalize_name(item.filename) == requested]
    if len(exact) == 1:
        return _resolved(exact[0], reason="explicit_filename")
    display_requested = " ".join((filename or "").split())
    if not exact:
        return FileReferenceResolution(
            status="no_match",
            candidates=names,
            requested_name=display_requested,
            reason="explicit_filename_unmatched",
        )
    return FileReferenceResolution(
        status="ambiguous",
        candidates=tuple(item.filename for item in exact),
        requested_name=display_requested,
        reason="explicit_filename_ambiguous",
    )


def _resolution_from_matches(
    matched: Sequence[FileRefCandidate],
    *,
    single_reason: str,
    multi_reason: str,
) -> FileReferenceResolution | None:
    """Map 0/1/N name-or-content hits to None / resolved / ambiguous."""
    if len(matched) == 1:
        return _resolved(matched[0], reason=single_reason)
    if len(matched) > 1:
        return FileReferenceResolution(
            status="ambiguous",
            candidates=tuple(item.filename for item in matched),
            reason=multi_reason,
        )
    return None


def _strip_extension(filename: str) -> str:
    head, separator, _tail = filename.rpartition(".")
    return head if separator and head else filename


def _stem_token_matches(
    haystack: str,
    stem: str,
    *,
    haystack_words: Sequence[str] | None = None,
) -> bool:
    """True when the full extension-stripped stem occurs as a bounded token in the ask.

    Single plain stems (``обращение`` for ``Обращение.docx``) are allowed: among
    several thread files uniqueness still gates resolution. Inflected prose
    (``обращением``) stays unbounded and does not match (055). A missing space
    after the document-role noun (``файлаобращение``) is still a named reference:
    the role prefix is structural, not a title inflection.

    Digit-only / otherwise-too-short stems (``3.pdf``) match only when the ask
    *introduces* them as a file name — doc-role, name-pointer, or glued role —
    so bare «за 3 минуты» does not steal ``3.pdf`` (055).
    """
    words = list(haystack_words) if haystack_words is not None else _name_words(haystack)
    if len(stem) >= _MIN_NAME_MATCH_CHARS:
        if _occurs_as_bounded_token(haystack, stem):
            return True
        return _occurs_glued_after_doc_role(haystack, stem)
    if not stem or not stem.isalnum():
        return False
    if _short_stem_introduced_in_ask(words, stem):
        return True
    return _occurs_glued_after_doc_role(haystack, stem, allow_short=True)


def _short_stem_introduced_in_ask(haystack_words: Sequence[str], stem: str) -> bool:
    """True when ``stem`` is a bounded token right after a file-name introducer.

    Covers «файл 3», «файле 3», «файлет 3» (role typo), «с названием 3», «в БД 3».
    """
    stem_l = stem.casefold()
    for index, word in enumerate(haystack_words):
        if word != stem_l:
            continue
        if index == 0:
            continue
        prev = haystack_words[index - 1]
        if prev in _DOC_ROLE_TOKENS or prev in _NAME_POINTER_TOKENS:
            return True
        if _token_extends_doc_role(prev):
            return True
    return False


def _token_extends_doc_role(token: str) -> bool:
    """True for a doc-role token with a short alphabetic typo suffix («файлет»)."""
    if token in _DOC_ROLE_TOKENS:
        return True
    for prefix in _DOC_ROLE_PREFIXES:
        if not token.startswith(prefix):
            continue
        rem = token[len(prefix) :]
        if 0 < len(rem) <= _DOC_ROLE_TYPO_SUFFIX_MAX and rem.isalpha():
            return True
    return False


def _occurs_glued_after_doc_role(
    haystack: str,
    stem: str,
    *,
    allow_short: bool = False,
) -> bool:
    """True when a haystack token is exactly ``<doc-role><stem>`` (omitted space).

    ``файлаобращение`` → role ``файла`` + stem ``обращение``. Ordinary compounds
    that merely *contain* the stem (``обращением``) stay unmatched: they have no
    document-role prefix from the closed set. ``allow_short`` covers ``файл3``.
    """
    if len(stem) < _MIN_NAME_MATCH_CHARS and not allow_short:
        return False
    if not stem:
        return False
    for token in _name_words(haystack):
        if len(token) <= len(stem):
            continue
        for prefix in _DOC_ROLE_PREFIXES:
            if len(token) != len(prefix) + len(stem):
                continue
            if token.startswith(prefix) and token.endswith(stem):
                return True
    return False


def _leading_title_token_matches(haystack: str, stem: str) -> bool:
    """True when the ask names the leading title word of the file (``Скан`` → ``Скан 1_…``).

    Interior title words (``рынку`` inside ``Отчет по рынку``) are *not* evidence —
    that would turn ordinary prose into a false document reference (055). Only the
    first alphabetic token of the stem counts; uniqueness still gates resolution, so
    a shared prefix (``Скан`` among siblings) yields ``ambiguous`` over that subset.
    """
    lead = _leading_title_token(stem)
    if not lead:
        return False
    return _occurs_as_bounded_token(haystack, lead)


def _leading_title_token(stem: str) -> str:
    """First alphabetic title token of a stem, or empty when none qualifies."""
    words = _name_words(stem)
    if not words:
        return ""
    lead = words[0]
    if lead.isdigit() or len(lead) < _MIN_NAME_MATCH_CHARS:
        return ""
    return lead


def _leading_title_introduced_in_ask(haystack_words: Sequence[str], stem: str) -> bool:
    """True when the leading title token is preceded by a file-name introducer.

    Same structural introducers as short stems (``файл`` / ``название`` / role typo):
    «сделай сводку файла договор» names ``Договор_оказания_услуг.docx``; bare
    «подписали договор» does not (055).
    """
    lead = _leading_title_token(stem)
    if not lead:
        return False
    lead_l = lead.casefold()
    for index, word in enumerate(haystack_words):
        if word != lead_l:
            continue
        if index == 0:
            continue
        prev = haystack_words[index - 1]
        if prev in _DOC_ROLE_TOKENS or prev in _NAME_POINTER_TOKENS:
            return True
        if _token_extends_doc_role(prev):
            return True
    return False


def _stem_substantive_token_count(stem: str) -> int:
    """How many discriminating title tokens the stem carries (digits count)."""
    return sum(1 for word in _name_words(stem) if _run_word_is_substantive(word))


def _keep_weak_leading_title(stem: str) -> bool:
    """Whether a bare leading-title hit is enough to name this file weakly.

    * Single-token stems (``Обращение.docx``): the lead *is* the title.
    * Digit-sibling families (``Скан 1 …`` / ``Скан 2 …``): the shared alphabetic
      lead plus an immediate digit marks a named subset card.
    * Multi-word titles without that pattern (``Договор оказания услуг``): a bare
      lead in prose is not a file reference (055 / paste-text false card).
    """
    if _stem_substantive_token_count(stem) < 2:
        return True
    return _is_digit_sibling_family_stem(stem)


def _is_digit_sibling_family_stem(stem: str) -> bool:
    """True when the stem is ``<lead> <digit> …`` (sibling family sharing ``lead``)."""
    words = _name_words(stem)
    if len(words) < 2:
        return False
    lead = words[0]
    if lead.isdigit() or len(lead) < _MIN_NAME_MATCH_CHARS:
        return False
    return words[1].isdigit()


def _name_run_matches(haystack_words: Sequence[str], stem: str) -> bool:
    """True when a long-enough contiguous run of the file name occurs in the ask.

    Digit tokens are discriminators (``скан_2`` → ``Скан 2 _Приложение.pdf``), not
    fluff: they count as substantive even when shorter than the alphabetic minimum.
    """
    name_words = _name_words(stem)
    if len(name_words) < _MIN_NAME_RUN_WORDS:
        return False
    for size in range(len(name_words), _MIN_NAME_RUN_WORDS - 1, -1):
        for start in range(len(name_words) - size + 1):
            run = name_words[start : start + size]
            if not all(_run_word_is_substantive(word) for word in run):
                continue
            min_chars = _MIN_NAME_RUN_CHARS_WITH_DIGIT if any(word.isdigit() for word in run) else _MIN_NAME_RUN_CHARS
            if sum(len(word) for word in run) < min_chars:
                continue
            if _contains_word_run(haystack_words, run):
                return True
    return False


def _run_word_is_substantive(word: str) -> bool:
    """Alphabetic title words need length; digit tokens distinguish siblings (скан 1/2)."""
    if word.isdigit():
        return True
    return len(word) >= _MIN_NAME_RUN_WORD_CHARS


def _contains_word_run(haystack_words: Sequence[str], run: Sequence[str]) -> bool:
    width = len(run)
    if not width:
        return False
    return any(haystack_words[index : index + width] == run for index in range(len(haystack_words) - width + 1))


def _name_words(text: str) -> list[str]:
    """Split a name or an ask into case-folded words (any non-alphanumeric is a separator)."""
    words: list[str] = []
    current: list[str] = []
    for ch in text.casefold():
        if ch.isalnum():
            current.append(ch)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def _occurs_as_bounded_token(haystack: str, needle: str) -> bool:
    """True when ``needle`` occurs in ``haystack`` delimited by non-alphanumerics.

    ``обращение`` must not match inside ``обращением``: substring hits inflate a
    plain word into evidence of a document reference (055).
    """
    start = haystack.find(needle)
    while start != -1:
        end = start + len(needle)
        left_bounded = start == 0 or not haystack[start - 1].isalnum()
        right_bounded = end == len(haystack) or not haystack[end].isalnum()
        if left_bounded and right_bounded:
            return True
        start = haystack.find(needle, start + 1)
    return False


#: Doc-role stem scan steps: stop (keep the stem so far), skip the token and
#: keep scanning, or fail (the ask only named a document *kind*, not a file).
_STEP_STOP = 0
_STEP_SKIP = 1
_STEP_FAIL = 2
_STEP_TAKE = 3


def _doc_role_step(
    token: str,
    *,
    has_stem: bool,
    attribute_bridge: bool,
) -> tuple[int, bool | None]:
    """Classify one token after a doc-role introducer.

    Returns ``(step, attribute_bridge)``; ``None`` keeps the caller's flag.
    """
    if token in _NAME_POINTER_TOKENS:
        # Explicit title deixis — not an attribute NP; keep collecting.
        return (_STEP_STOP if has_stem else _STEP_SKIP), (None if has_stem else False)
    if token in _DOC_ROLE_TOKENS:
        return (_STEP_STOP if has_stem else _STEP_SKIP), None
    if token in _ATTRIBUTIVE_BRIDGE_TOKENS:
        return (_STEP_STOP if has_stem else _STEP_SKIP), (None if has_stem else True)
    if token in _CONTENT_STOP_TOKENS or len(token) < _MIN_NAME_MATCH_CHARS:
        if has_stem:
            return _STEP_STOP, None
        if attribute_bridge:
            # Still inside «документ с …» glue — keep scanning.
            return _STEP_SKIP, None
        # Role then ordinary glue («файлы а в СЭД») is not a filename stem.
        return _STEP_FAIL, None
    return _STEP_TAKE, None


def _stem_parts_after_doc_role(words: Sequence[str], *, role_index: int) -> list[str]:
    """Content tokens immediately after a doc-role introducer (bounded).

    Bare ``файл заявление`` → stem. Attributive ``документ с/про/о X`` (same bridge
    set as ``ask_is_attributive_document_probe``) is *not* a filename — returning
    empty refuses inventing ``named_file_absent`` for corpus/EDMS asks
    (alive 2026-12-03). Name-pointer bridges (``файл с названием X``) still
    collect the title after the pointer token. Ordinary stops («и», «для») are
    skipped without marking an attribute NP.
    """
    stem_parts: list[str] = []
    attribute_bridge = False
    for nxt in words[role_index + 1 :]:
        step, bridge = _doc_role_step(
            nxt,
            has_stem=bool(stem_parts),
            attribute_bridge=attribute_bridge,
        )
        if bridge is not None:
            attribute_bridge = bridge
        if step is _STEP_STOP:
            break
        if step is _STEP_SKIP:
            continue
        if step is _STEP_FAIL:
            return []
        if attribute_bridge and not stem_parts:
            return []
        stem_parts.append(nxt)
        if len(stem_parts) >= 3:
            break
    return stem_parts


def _doc_role_introduced_absent_stem(
    candidates: Sequence[FileRefCandidate],
    *,
    hint_text: str,
) -> str:
    """Stem after a doc-role («файл заявление») that matches no candidate — else empty.

    Structural: *singular* doc-role introducer + following content token(s). Plural
    roles («файлы») name the upload set, not a title. When that stem is absent from
    every candidate filename, the ask named a file the dialog does not hold —
    sticky active_document must not answer about a different upload (alive).
    """
    if not FileReferencePolicy.ask_engages_file_identity(hint_text):
        return ""
    words = _name_words(hint_text[:_HINT_SCAN_CHARS])
    if not words:
        return ""
    for index, word in enumerate(words):
        if word not in _DOC_ROLE_TOKENS and not _token_extends_doc_role(word):
            continue
        # Plural doc-role = set deixis, never a missing local title.
        if word in _PLURAL_DOC_ROLE_TOKENS:
            continue
        stem_parts = _stem_parts_after_doc_role(words, role_index=index)
        if not stem_parts:
            continue
        probe = f"файл {' '.join(stem_parts)}"
        if FileReferencePolicy.match_names(candidates, hint_text=probe):
            return ""
        names = {_normalize_name(item.filename) for item in candidates}
        joined = _normalize_name(" ".join(stem_parts))
        if any(joined and joined in name for name in names):
            return ""
        return " ".join(stem_parts)
    return ""


def _names_foreign_document(candidates: Sequence[FileRefCandidate], *, hint_text: str) -> bool:
    """True when the text names a document the dialog does not hold."""
    return bool(_first_foreign_document_token(candidates, hint_text=hint_text))


def _first_foreign_document_token(candidates: Sequence[FileRefCandidate], *, hint_text: str) -> str:
    """First ``name.ext`` token in the ask that matches no candidate (empty if none).

    Structural test, not a phrase list: a token carrying a supported document
    extension (registry owned by ``domain.attachments.policies``) that matches no
    candidate name means the user asked for *another* file. Without this, a thread
    with a single file would answer about the wrong document.
    """
    haystack = _normalize_text(hint_text[:_HINT_SCAN_CHARS])
    if not haystack:
        return ""
    names = {_normalize_name(item.filename) for item in candidates}
    extensions = supported_document_extensions()
    for token in haystack.split():
        cleaned = token.strip(_TOKEN_TRIM)
        dot = cleaned.rfind(".")
        if dot <= 0 or cleaned[dot:] not in extensions:
            continue
        if _token_identifies_candidate(cleaned, names):
            continue
        return cleaned
    return ""


def _token_identifies_candidate(token: str, names: set[str]) -> bool:
    """True when a ``name.ext`` token refers to one of the candidate files.

    A stored name may contain spaces, so the ask may quote only its tail
    ("9.03-2025.pdf" for "СФУТ 9.03-2025.pdf"): containment in either direction,
    on the whole token or on its extension-less stem, counts as identification.
    """
    if not names:
        return False
    stem = token.rpartition(".")[0]
    for name in names:
        if token in name:
            return True
        name_stem = name.rpartition(".")[0]
        if len(stem) < _MIN_NAME_MATCH_CHARS or len(name_stem) < _MIN_NAME_MATCH_CHARS:
            continue
        if stem in name_stem or name_stem in stem:
            return True
    return False


def _format_names(names: Sequence[str]) -> str:
    seen: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
        if len(seen) >= _MAX_LISTED_NAMES:
            break
    return ", ".join(f"«{name}»" for name in seen)


def _content_probe_tokens(hint_text: str) -> tuple[str, ...]:
    """Topical tokens from the ask after stripping file-name introducers."""
    words = _name_words(hint_text[:_HINT_SCAN_CHARS])
    probe: list[str] = []
    for word in words:
        if word in _DOC_ROLE_TOKENS or word in _NAME_POINTER_TOKENS or word in _CONTENT_STOP_TOKENS:
            continue
        if _token_extends_doc_role(word):
            continue
        if len(word) < _MIN_CONTENT_TOKEN_CHARS:
            continue
        if word not in probe:
            probe.append(word)
    if not probe:
        return ()
    if len(probe) == 1:
        return tuple(probe) if len(probe[0]) >= _MIN_SINGLE_CONTENT_TOKEN_CHARS else ()
    if sum(len(token) for token in probe) < _MIN_CONTENT_PROBE_CHARS:
        return ()
    return tuple(probe)


def _normalize_name(filename: str) -> str:
    return _normalize_text(filename)


def _normalize_text(text: str) -> str:
    """Trim + collapse whitespace + casefold; keeps filename punctuation intact."""
    return " ".join(text.split()).casefold()


__all__ = [
    "AMBIGUOUS_CHOICE_REASONS",
    "CandidateScore",
    "FileRefCandidate",
    "FileReferencePolicy",
    "FileReferenceResolution",
    "FileReferenceStatus",
    "ResolverConfig",
    "ResolverWeights",
    "last_mentioned_attachment_id",
    "ranking_summary",
    "score_candidates",
]
