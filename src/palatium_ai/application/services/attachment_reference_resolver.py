# src/palatium_ai/application/services/attachment_reference_resolver.py

"""Resolve a thread-bound file reference before ``platform.read_attachment`` (055, 070).

The worker path must turn «этот файл / тот документ» into an ``attachment_id`` without
asking the model to invent one. The repository is the only registry of what the thread
holds (``list_for_thread``, owner-scoped + ``FORCE RLS``), and the choice itself is a
pure policy — no LLM judgement about *which* file the user meant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from palatium_ai.application.orchestration.policy import resolver_config, shipped_policy_version
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.attachments.content import AttachmentContent
from palatium_ai.domain.hitl.file_choice import PendingFileChoice
from palatium_ai.domain.policies.file_reference import (
    AMBIGUOUS_CHOICE_REASONS,
    FileRefCandidate,
    FileReferencePolicy,
    FileReferenceResolution,
    ranking_summary,
    score_candidates,
)
from palatium_ai.domain.policies.pending_file_choice import PendingFileChoicePolicy
from palatium_ai.domain.ports.blob_store import BlobNotFoundError

if TYPE_CHECKING:
    from palatium_ai.domain.attachments.models import Attachment
    from palatium_ai.domain.ports.attachments import AttachmentRepositoryPort
    from palatium_ai.domain.ports.blob_store import BlobStorePort

logger = get_logger(__name__)

#: Row states whose body may be read / lazily parsed (mirrors AttachmentReadService).
_USABLE = frozenset({"ready", "indexed"})
#: Cap on derived/OCR preview loaded for topical matching (same as policy).
_SEARCH_PREVIEW_CHARS = 4_000


class AttachmentReferenceResolver:
    """Owner + thread scoped reference resolution for the re-read path."""

    def __init__(
        self,
        *,
        repository: AttachmentRepositoryPort,
        blob_store: BlobStorePort | None = None,
    ) -> None:
        self._repository = repository
        self._blob_store = blob_store

    @traceable(name="attachment_reference.resolve")
    async def resolve(
        self,
        *,
        user_id: str,
        thread_id: str,
        hint_text: str = "",
        filename: str = "",
        all_requested: bool = False,
        active_document_id: UUID | None = None,
        turn_id: str = "",
    ) -> FileReferenceResolution:
        """Return a typed resolution; refusals carry user-safe candidate names.

        ``all_requested`` is the explicit-plurality case («сравни оба файла»): Intent
        already decided the ask spans the whole set, so the resolver returns every
        readable file instead of refusing with ``several_thread_files``. Identity is
        still code-owned — the model only said "all of them" (055).

        ``active_document_id`` is the dialog's current document from ``TurnState``. It
        only breaks ties when ordering the names of an ``ambiguous`` outcome: a default
        pick never outranks a file the ask actually named (055).

        ``turn_id`` is the join key back to the turn (C8b): the resolver runs before
        routing, so without it the log answered "what" but not "for which ask".

        Within one IntentService turn, identical ask identity reuses the memo
        (``turn_file_reference_memo``) so pre-graph / mid-graph / researcher do not
        re-score the same registry snapshot (sprint C).
        """
        from palatium_ai.application.services.turn_file_reference_memo import (
            TurnFileReferenceMemo,
            get_file_reference_memo,
        )

        scoped_thread = (thread_id or "").strip()
        if not scoped_thread:
            # The read path is thread-scoped by contract (P0-A): without an id no
            # row can be selected. Log the missing binding instead of letting an
            # empty result read as "this dialog has no files" (055, 020).
            logger.warning(
                "attachment_reference.resolve_failed",
                thread_id="",
                turn_id=turn_id,
                reason="thread_id_missing",
                user_scoped=bool((user_id or "").strip()),
            )
            return FileReferenceResolution(status="no_candidates", reason="thread_has_no_files")
        memo = get_file_reference_memo()
        memo_key = TurnFileReferenceMemo.key(
            hint_text=hint_text,
            filename=filename,
            all_requested=all_requested,
            active_document_id=str(active_document_id) if active_document_id is not None else "",
        )
        cached = _peek_memo(memo, memo_key, scoped_thread=scoped_thread, turn_id=turn_id)
        if cached is not None:
            return cached
        resolution = await self._resolve_uncached(
            user_id=user_id,
            scoped_thread=scoped_thread,
            hint_text=hint_text,
            filename=filename,
            all_requested=all_requested,
            active_document_id=active_document_id,
            turn_id=turn_id,
        )
        if memo is not None:
            memo.store(memo_key, resolution)
        return resolution

    async def _resolve_uncached(
        self,
        *,
        user_id: str,
        scoped_thread: str,
        hint_text: str,
        filename: str,
        all_requested: bool,
        active_document_id: UUID | None,
        turn_id: str,
    ) -> FileReferenceResolution:
        """Registry + policy path once the turn memo has no hit."""
        cfg = resolver_config()
        attachments = await self._repository.list_for_thread(scoped_thread, user_id=user_id)
        candidates = _usable_candidates(attachments)
        resolution = (
            FileReferencePolicy.resolve_all(candidates)
            if all_requested
            else FileReferencePolicy.resolve(
                candidates,
                hint_text=hint_text,
                filename=filename,
                active_document_id=active_document_id,
                cfg=cfg,
            )
        )
        # Name miss with several files: enrich from MinIO derived/OCR text and retry
        # so «файл про иван-чай» can uniquely resolve ht_1-5.webp (055 / registry SoT).
        if (
            not all_requested
            and not (filename or "").strip()
            and resolution.status == "ambiguous"
            and resolution.reason == "several_thread_files"
            and (hint_text or "").strip()
            and self._blob_store is not None
        ):
            enriched = await self._candidates_with_search_text(attachments, turn_id=turn_id)
            if any(item.search_text for item in enriched):
                candidates = enriched
                resolution = FileReferencePolicy.resolve(
                    enriched,
                    hint_text=hint_text,
                    active_document_id=active_document_id,
                    cfg=cfg,
                )
        if not candidates and attachments:
            resolution = resolution.model_copy(update={"reason": "thread_files_not_readable"})
        scores = score_candidates(
            candidates,
            cfg=cfg,
            mention=hint_text,
            active_document_id=active_document_id,
        )
        score_top, score_margin = ranking_summary(scores)
        # The spread describes an *ambiguous set*: for a resolved turn there is no card
        # whose order it could explain, and reporting the runner-up's score there would
        # read as doubt about a decision the structural rules already made.
        ranking_fields: dict[str, float | None] = (
            {"score_top": score_top, "score_margin": score_margin} if resolution.status == "ambiguous" else {}
        )
        if resolution.status != "resolved":
            # This resolver runs on *every* turn (the paraphrased-file-name probe), so a
            # thread with no files yet is the ordinary case, not an incident: logging it
            # at WARNING put a "failure" line on every greeting and buried the genuine
            # refusals. Policy-ambiguous outcomes (several_thread_files, …) are also
            # expected — they mint a file-choice card — so they stay at info. WARNING
            # remains for no_match / resolver failures / thread_id_missing (040, 055).
            empty_thread = resolution.status == "no_candidates" and resolution.reason == "thread_has_no_files" and not attachments
            policy_ambiguous = (resolution.status == "ambiguous" and resolution.reason in AMBIGUOUS_CHOICE_REASONS) or (
                all_requested and resolution.status == "ambiguous"
            )
            if empty_thread:
                log_failure = logger.debug
                event_name = "attachment_reference.resolve_failed"
            elif policy_ambiguous:
                log_failure = logger.info
                event_name = "attachment_reference.resolve_ambiguous"
            else:
                log_failure = logger.warning
                event_name = "attachment_reference.resolve_failed"
            log_failure(
                event_name,
                thread_id=scoped_thread,
                turn_id=turn_id,
                status=resolution.status,
                reason=resolution.reason,
                candidate_count=len(candidates),
                # Counts only: file names are user content and stay out of logs (020).
                thread_file_count=len(attachments),
            )
        agent_metrics.record_attachment_read(
            kind=f"reference_{resolution.status}",
            ocr_applied=False,
            ocr_engine="none",
            ocr_cached=False,
        )
        logger.info(
            "attachment_reference.resolve",
            thread_id=scoped_thread,
            turn_id=turn_id,
            status=resolution.status,
            reason=resolution.reason,
            candidate_count=len(candidates),
            thread_file_count=len(attachments),
            resolved_count=len(resolution.attachment_ids),
            all_requested=all_requested,
            # Ranking diagnostics only: names never reach the log (020), so a card whose
            # order looks wrong is debugged from the score spread, not from the titles.
            **ranking_fields,
            policy_version=shipped_policy_version(),
        )
        return resolution

    async def thread_has_readable_files(self, *, user_id: str, thread_id: str) -> bool:
        """True when the attachment registry holds at least one readable row.

        Dialog-turn payloads age out of the window; the registry is the SoT for
        ``has_thread_files`` on Intent (055) — same source the UI «Все файлы» uses.
        """
        scoped_thread = (thread_id or "").strip()
        owner = (user_id or "").strip()
        if not scoped_thread or not owner:
            return False
        attachments = await self._repository.list_for_thread(scoped_thread, user_id=owner)
        return any(item.status in _USABLE for item in attachments)

    async def resolve_choice_answer(
        self,
        *,
        user_id: str,
        thread_id: str,
        choice: PendingFileChoice,
        user_text: str,
        turn_id: str = "",
    ) -> FileReferenceResolution | None:
        """Resolve the user's worded answer to an open file-choice card (B2).

        Only the files the card displayed are candidates, in the order it displayed
        them: «второй» is a statement about the screen, and a name is matched against
        that same short list (never against the whole thread, which is what made the
        unanswered card loop back). ``None`` means "the words did not answer the
        question": the pending choice expires and the turn runs its ordinary path.

        The answer is evidence, so no preview enrichment happens for a named or ordinal
        pick; the derived/OCR text is read only when the user described the file
        («файл про иван чай») instead of naming it.
        """
        owner = (user_id or "").strip()
        scoped_thread = (thread_id or "").strip()
        if not owner or not scoped_thread:
            return None
        attachments = await self._repository.list_for_thread(scoped_thread, user_id=owner)
        rows = _card_rows(attachments, choice)
        if len(rows) < 2:
            # A card option was deleted (or renamed) since it was minted: the user cannot
            # answer a question about a list that no longer exists, and a narrow set must
            # never be read as "the only remaining file" (020 fail-closed).
            logger.info(
                "attachment_reference.pending_choice_expired",
                thread_id=scoped_thread,
                turn_id=turn_id,
                reason="card_files_gone",
                candidate_count=len(rows),
                card_option_count=len(choice.names),
            )
            return None
        plain = _usable_candidates(rows)
        pick = PendingFileChoicePolicy.select(choice, plain, user_text=user_text)
        if pick is None and self._blob_store is not None:
            enriched = await self._candidates_with_search_text(rows, turn_id=turn_id)
            if any(item.search_text for item in enriched):
                pick = PendingFileChoicePolicy.select(choice, enriched, user_text=user_text)
        if pick is None:
            logger.info(
                "attachment_reference.pending_choice_unanswered",
                thread_id=scoped_thread,
                turn_id=turn_id,
                reason="no_evidence",
                candidate_count=len(plain),
            )
            return None
        logger.info(
            "attachment_reference.pending_choice",
            thread_id=scoped_thread,
            turn_id=turn_id,
            status="resolved",
            reason=pick.reason,
            candidate_count=len(plain),
        )
        return FileReferenceResolution(
            status="resolved",
            attachment_id=pick.candidate.attachment_id,
            filename=pick.candidate.filename,
            candidates=(pick.candidate.filename,),
            reason=pick.reason,
        )

    async def resolve_explicit(
        self,
        *,
        user_id: str,
        thread_id: str,
        filename: str,
        turn_id: str = "",
    ) -> FileReferenceResolution:
        """Resolve a pick from the file-choice card (explicit user selection).

        The card offers one option per *name*; the thread may hold several rows with
        the same name (re-uploads). Those rows are indistinguishable to the user, so
        the newest usable row wins — the repository lists newest first. Anything else
        is the ordinary fail-closed resolution (020).
        """
        attachments = await self._repository.list_for_thread((thread_id or "").strip(), user_id=user_id)
        candidates = _usable_candidates(attachments)
        resolution = FileReferencePolicy.resolve(candidates, filename=filename)
        if resolution.status == "ambiguous" and resolution.reason == "explicit_filename_ambiguous":
            wanted = _normalized(filename)
            newest = next((item for item in candidates if _normalized(item.filename) == wanted), None)
            if newest is not None:
                resolution = FileReferenceResolution(
                    status="resolved",
                    attachment_id=newest.attachment_id,
                    filename=newest.filename,
                    candidates=(newest.filename,),
                    reason="card_choice_duplicate_name_newest",
                )
        if resolution.status != "resolved":
            logger.warning(
                "attachment_reference.resolve_explicit_failed",
                thread_id=(thread_id or "").strip(),
                turn_id=turn_id,
                status=resolution.status,
                reason=resolution.reason,
                candidate_count=len(candidates),
                thread_file_count=len(attachments),
            )
        logger.info(
            "attachment_reference.resolve_explicit",
            thread_id=(thread_id or "").strip(),
            turn_id=turn_id,
            status=resolution.status,
            reason=resolution.reason,
            candidate_count=len(candidates),
            thread_file_count=len(attachments),
        )
        return resolution

    async def _candidates_with_search_text(
        self,
        attachments: list[Attachment],
        *,
        turn_id: str = "",
    ) -> tuple[FileRefCandidate, ...]:
        """Load truncated derived/OCR previews for usable rows (MinIO / blob)."""
        out: list[FileRefCandidate] = []
        for item in attachments:
            if item.status not in _USABLE:
                continue
            preview = await self._load_search_preview(item, turn_id=turn_id)
            out.append(
                FileRefCandidate(
                    attachment_id=item.id,
                    filename=item.filename,
                    search_text=preview,
                    created_at=item.created_at,
                )
            )
        return tuple(out)

    async def _load_search_preview(self, attachment: Attachment, *, turn_id: str = "") -> str:
        if self._blob_store is None or not attachment.derived_text_key:
            return ""
        try:
            raw = await self._blob_store.read_bytes(attachment.derived_text_key)
        except BlobNotFoundError:
            return ""
        except Exception:  # noqa: BLE001  # preview is optimisations-only; never fail the turn (030.8)
            logger.warning(
                "attachment_reference.search_preview_failed",
                attachment_id=str(attachment.id),
                turn_id=turn_id,
                reason="blob_read_error",
            )
            return ""
        try:
            content = AttachmentContent.model_validate_json(raw)
        except Exception:  # noqa: BLE001  # corrupt derived JSON → skip content match
            return ""
        return (content.safe_text or "")[:_SEARCH_PREVIEW_CHARS]


def _peek_memo(
    memo: object | None,
    memo_key: str,
    *,
    scoped_thread: str,
    turn_id: str,
) -> FileReferenceResolution | None:
    """Return a turn-memo hit when present; log ``resolve_memo`` once."""
    from palatium_ai.application.services.turn_file_reference_memo import TurnFileReferenceMemo

    if not isinstance(memo, TurnFileReferenceMemo):
        return None
    cached = memo.peek(memo_key)
    if cached is None:
        return None
    logger.info(
        "attachment_reference.resolve_memo",
        thread_id=scoped_thread,
        turn_id=turn_id,
        status=cached.status,
        reason=cached.reason,
    )
    return cached


def _card_rows(attachments: list[Attachment], choice: PendingFileChoice) -> list[Attachment]:
    """The card's files as rows, in the card's order (newest row per name).

    Duplicate names are one option on the card, so the newest usable row carries the
    option — the same tie-break ``resolve_explicit`` applies to a click (070).
    """
    usable = [item for item in attachments if item.status in _USABLE]
    by_name: dict[str, Attachment] = {}
    for item in usable:
        by_name.setdefault(_normalized(item.filename), item)
    ordered: list[Attachment] = []
    for name in choice.names:
        row = by_name.get(_normalized(name))
        if row is not None:
            ordered.append(row)
    return ordered


def _usable_candidates(attachments: list[Attachment]) -> tuple[FileRefCandidate, ...]:
    """Rows whose body may be read, mapped to the pure-policy candidate type."""
    return tuple(
        FileRefCandidate(
            attachment_id=item.id,
            filename=item.filename,
            created_at=item.created_at,
        )
        for item in attachments
        if item.status in _USABLE
    )


def _normalized(filename: str) -> str:
    return " ".join((filename or "").split()).casefold()


__all__ = ["AttachmentReferenceResolver"]
