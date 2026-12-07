# src/palatium_ai/domain/policies/attachment_stickiness.py

"""When session sticky attachments may fence the current turn (Super Brain SB1/SB2).

Sticky ``pending_attachment_ids`` must not poison every follow-up: Continuity clears
dialog prior whenever ``untrusted_context`` is non-empty, which stuck the model on
the last upload (webp) and hid earlier document context.

Rules (structural, no phrase lists — 055):
- Explicit upload ids always fence.
- Session pending is NOT auto-restored into the fence at turn start.
- Mid-graph rehydrate only when Continuity ``trust_prior_for_workers`` and
  format / answer+refers_to_prior:
  ``answer`` → only a **user** turn containing the Continuity needle may bind;
  ``format`` → the assistant turn the needle identifies, else the answer the request
  immediately follows (positional last resort). Assistant-only mention is never a
  bind for ``answer``; session pending never binds either kind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import FILE_REFERENCE_DEFAULT, TRANSFORMATION_DEFAULT

if TYPE_CHECKING:
    from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
    from palatium_ai.domain.policies.types import ContinuationKind, FileReferenceKind, TransformationKind

RehydrateSource = Literal["user_prior", "message_binding", "none"]


class AttachmentStickinessDecision(BaseModel):
    """Outcome for entry-time sticky resolve."""

    model_config = {"frozen": True}

    restore_ids: tuple[UUID, ...] = ()
    clear_pending: bool = False
    reason: str = Field(min_length=1, max_length=128)


class AttachmentRehydrateDecision(BaseModel):
    """Outcome for mid-graph fence rehydrate after Continuity."""

    model_config = {"frozen": True}

    attachment_ids: tuple[UUID, ...] = ()
    clear_pending: bool = False
    reason: str = Field(min_length=1, max_length=128)
    rehydrate_source: RehydrateSource = "none"


class AttachmentStickinessPolicy:
    """Pure domain policy: sticky restore / clear / format-path rehydrate."""

    @classmethod
    def decide_entry(
        cls,
        *,
        explicit_ids: tuple[UUID, ...] | list[UUID] | None,
        pending_ids: tuple[UUID, ...] | list[UUID],
    ) -> AttachmentStickinessDecision:
        """Entry fence: explicit uploads only; never auto-restore session pending."""
        if explicit_ids:
            ids = tuple(explicit_ids)
            return AttachmentStickinessDecision(
                restore_ids=ids,
                clear_pending=False,
                reason="explicit_upload",
            )
        if pending_ids:
            # Keep pending in session for SB2 rehydrate; do not fence this turn.
            return AttachmentStickinessDecision(
                restore_ids=(),
                clear_pending=False,
                reason="skip_sticky_restore",
            )
        return AttachmentStickinessDecision(
            restore_ids=(),
            clear_pending=False,
            reason="no_attachments",
        )

    @classmethod
    def decide_rehydrate(
        cls,
        *,
        continuation_kind: ContinuationKind | str,
        refers_to_prior: bool,
        has_turn_attachments: bool,
        dialog: DialogTurnWindow | None,
        prior_context: str | None,
        trust_prior_for_workers: bool = False,
        transformation: TransformationKind | str = TRANSFORMATION_DEFAULT,
        choice_slot_filled: bool = False,
        file_reference: FileReferenceKind | str = FILE_REFERENCE_DEFAULT,
        user_text: str | None = None,
    ) -> AttachmentRehydrateDecision:
        """After Continuity: optionally re-fence dialog-bound attachments for format.

        Rehydrate only when Continuity trusted prior for workers — a bare
        ``continuation_kind=format`` after false-format demote must clear sticky,
        not bring the PDF fence back (055).

        Grounding mode is **not** an input here (I6 / SPEC-002 §4). The deleted branch
        skipped the re-read exactly when ``grounding="required"`` — so the one turn that
        needed the document's text was the turn that never got it (18/18 turns). What this
        decision binds is the *dialog turn that carried the upload*; the caller re-reads
        those ids from storage (``turn_attachment_context.rehydrate``), so the fence holds
        fresh content, not session-pending OCR from an older upload.

        A content transform (expand / shorten / rewrite) is answered from the prior
        **text**, not from its source file: fencing the last turn's upload lets the
        worker re-analyse that document and lose the ask ("перепиши ответ короче"
        turned into "сравнение файлов"). The transformation axis therefore wins over
        the positional bind (055).

        A closed HITL choice slot is fulfilled from ``rewritten_query``; re-fencing
        sticky uploads turned the pick into an attachment-grounded menu echo (055).
        When Continuity already promoted ``file_reference=thread_file`` (named ask
        recovered from the rewrite), keep pending so a failed resolve can still
        retry — do not clear the session fence out from under storage re-read.
        """
        if has_turn_attachments:
            return AttachmentRehydrateDecision(reason="already_fenced", rehydrate_source="none")
        kind = str(continuation_kind)
        # Current ask names a file: that identity wins over sticky prior fence (alive
        # «файл заявление» after a contract compare must not keep the contracts).
        named_now = cls._ids_named_by_current_ask(dialog, user_text=user_text)
        if named_now is not None:
            if not named_now:
                return AttachmentRehydrateDecision(
                    clear_pending=True,
                    reason="clear_pending:named_file_absent",
                    rehydrate_source="none",
                )
            return AttachmentRehydrateDecision(
                attachment_ids=named_now,
                clear_pending=False,
                reason="rehydrate_named_ask",
                rehydrate_source="user_prior",
            )
        # Continuity already cleared the file axis (identity / dialog-meta / social):
        # never rehydrate a prior fence from continuation_kind alone.
        if str(file_reference) != "thread_file" and kind not in {"answer", "format"}:
            return AttachmentRehydrateDecision(
                clear_pending=True,
                reason=f"clear_pending:{kind}",
                rehydrate_source="none",
            )
        if choice_slot_filled:
            return cls._rehydrate_after_choice_slot(
                kind=kind,
                file_reference=file_reference,
                dialog=dialog,
                prior_context=prior_context,
            )
        # Content transform over *prose* must not re-fence the last upload
        # («перепиши короче» → re-analysis). When Continuity already bound
        # ``file_reference=thread_file`` (document-analysis follow-up / «полный
        # разбор файла»), the source IS the file — keep pending and fall through
        # to the rehydrate bind instead of clearing the fence (alive doc continuity).
        if TransformPolicy.needs_reason_over_prior(transformation) and str(file_reference) != "thread_file":
            return AttachmentRehydrateDecision(
                clear_pending=True,
                reason="clear_pending:transform_over_prior",
                rehydrate_source="none",
            )
        file_bound = trust_prior_for_workers and (kind == "format" or (kind == "answer" and refers_to_prior))
        dialog_meta_clear = cls._dialog_meta_clear_decision(file_bound=file_bound, user_text=user_text)
        if dialog_meta_clear is not None:
            return dialog_meta_clear
        if not file_bound:
            return cls._rehydrate_when_unbound(
                kind=kind,
                file_reference=file_reference,
                dialog=dialog,
                prior_context=prior_context,
            )
        ids, source = cls.attachment_ids_for_prior(
            dialog,
            prior_context=prior_context,
            continuation_kind=kind,
        )
        if not ids:
            return AttachmentRehydrateDecision(
                reason="no_dialog_attachment_refs",
                rehydrate_source=source,
            )
        return AttachmentRehydrateDecision(
            attachment_ids=ids,
            clear_pending=False,
            reason="rehydrate_prior_attachments",
            rehydrate_source=source,
        )

    @staticmethod
    def _dialog_meta_clear_decision(
        *,
        file_bound: bool,
        user_text: str | None,
    ) -> AttachmentRehydrateDecision | None:
        """Dialog-meta ask: never fence a document from trusted prior (alive)."""
        if not file_bound or not (user_text or "").strip():
            return None
        from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy

        if not DialogMetaPolicy.is_dialog_meta_ask(user_text):
            return None
        return AttachmentRehydrateDecision(
            clear_pending=True,
            reason="clear_pending:dialog_meta",
            rehydrate_source="none",
        )

    @classmethod
    def _rehydrate_after_choice_slot(
        cls,
        *,
        kind: str,
        file_reference: FileReferenceKind | str,
        dialog: DialogTurnWindow | None,
        prior_context: str | None,
    ) -> AttachmentRehydrateDecision:
        """HITL choice closed: fence thread_file, else clear pending (055)."""
        if str(file_reference) == "thread_file":
            # Continuity already bound the ask to a thread file. Fence it for
            # answer/format even when trust=False (HITL slot / rewrite demote):
            # keep_pending alone left workers inventing over an empty fence
            # («раскрой» / chain «подробнее» — alive).
            if kind in {"answer", "format"}:
                ids, source = cls._ids_for_thread_file_fence(
                    dialog,
                    prior_context=prior_context,
                    continuation_kind=kind,
                )
                if ids:
                    return AttachmentRehydrateDecision(
                        attachment_ids=ids,
                        clear_pending=False,
                        reason="rehydrate_prior_attachments",
                        rehydrate_source=source,
                    )
            return AttachmentRehydrateDecision(
                clear_pending=False,
                reason="keep_pending:choice_slot_thread_file",
                rehydrate_source="none",
            )
        return AttachmentRehydrateDecision(
            clear_pending=True,
            reason="clear_pending:choice_slot_filled",
            rehydrate_source="none",
        )

    @classmethod
    def _rehydrate_when_unbound(
        cls,
        *,
        kind: str,
        file_reference: FileReferenceKind | str,
        dialog: DialogTurnWindow | None,
        prior_context: str | None,
    ) -> AttachmentRehydrateDecision:
        """No Continuity file bind: clear sticky unless a named thread_file remains."""
        # New topic / social / creative — always drop sticky. A stale
        # ``thread_file`` left on a demoted social ask must not keep_pending
        # without a fence (alive «что ещё» inventing).
        if kind not in {"answer", "format"}:
            return AttachmentRehydrateDecision(
                clear_pending=True,
                reason=f"clear_pending:{kind}",
                rehydrate_source="none",
            )
        # Named thread-file re-read: prefer fencing dialog ids so Researcher
        # sees the document even when Continuity demoted trust (alive). If no
        # ids resolve, keep session pending for a later storage retry (055).
        if str(file_reference) == "thread_file":
            ids, source = cls._ids_for_thread_file_fence(
                dialog,
                prior_context=prior_context,
                continuation_kind=kind,
            )
            if ids:
                return AttachmentRehydrateDecision(
                    attachment_ids=ids,
                    clear_pending=False,
                    reason="rehydrate_prior_attachments",
                    rehydrate_source=source,
                )
            return AttachmentRehydrateDecision(
                clear_pending=False,
                reason="keep_pending:thread_file",
                rehydrate_source="none",
            )
        return AttachmentRehydrateDecision(
            clear_pending=True,
            reason=f"clear_pending:{kind}",
            rehydrate_source="none",
        )

    @classmethod
    def _ids_named_by_current_ask(
        cls,
        dialog: DialogTurnWindow | None,
        *,
        user_text: str | None,
    ) -> tuple[UUID, ...] | None:
        """Ids uniquely named by the current ask, ``()`` on named miss, else ``None``.

        ``None`` = ask does not engage a file identity (leave sticky to prior path).
        Empty tuple = engaged identity but no candidate matches (clear sticky).
        """
        ask = (user_text or "").strip()
        if not ask or dialog is None or not dialog.turns:
            return None
        from palatium_ai.domain.memory.turns import ATTACHMENT_NAMES_PAYLOAD_KEY, parse_turn_attachment_ids
        from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy

        if not FileReferencePolicy.ask_engages_file_identity(ask):
            return None
        id_to_name: dict[UUID, str] = {}
        for turn in dialog.turns:
            ids = parse_turn_attachment_ids(turn.payload)
            names_raw = turn.payload.get(ATTACHMENT_NAMES_PAYLOAD_KEY) if isinstance(turn.payload, dict) else None
            names = [str(n).strip() for n in names_raw] if isinstance(names_raw, (list, tuple)) else []
            for index, attachment_id in enumerate(ids):
                if attachment_id in id_to_name:
                    continue
                name = names[index] if index < len(names) and names[index] else str(attachment_id)
                id_to_name[attachment_id] = name
        if not id_to_name:
            return None
        candidates = tuple(FileRefCandidate(attachment_id=aid, filename=name) for aid, name in id_to_name.items())
        matched = FileReferencePolicy.match_names(candidates, hint_text=ask)
        if len(matched) == 1:
            return (matched[0].attachment_id,)
        if len(matched) > 1:
            return tuple(item.attachment_id for item in matched)
        # Doc-role stem with zero name hits → clear sticky (honest no_match upstream).
        resolution = FileReferencePolicy.resolve(candidates, hint_text=ask)
        if resolution.status == "no_match" and resolution.reason in {
            "named_file_absent",
            "names_foreign_document",
        }:
            return ()
        return None

    @classmethod
    def _ids_for_thread_file_fence(
        cls,
        dialog: DialogTurnWindow | None,
        *,
        prior_context: str | None,
        continuation_kind: str,
    ) -> tuple[tuple[UUID, ...], RehydrateSource]:
        """Bind dialog uploads for a Continuity ``thread_file`` ask.

        Prefer Continuity's prior needle; when the prior was cleared (rewrite demote /
        empty trust) still fence the sole thread file so expand/detail cannot invent
        over an empty ``untrusted_context`` (alive).
        """
        ids, source = cls.attachment_ids_for_prior(
            dialog,
            prior_context=prior_context,
            continuation_kind=continuation_kind,
        )
        if ids:
            return ids, source
        if dialog is None or not dialog.turns:
            return (), "none"
        only = _single_thread_attachment(dialog.turns)
        if only:
            return only, "message_binding"
        return (), "none"

    @classmethod
    def thread_has_files(cls, dialog: DialogTurnWindow | None) -> bool:
        """True when any dialog turn carries uploaded attachment payload ids.

        Structural precondition for the Intent ``file_reference`` axis: a storage
        re-read can only target a file the thread actually holds (055). Reads the same
        turn payloads the fence binds from — one definition of «thread file».
        """
        if dialog is None:
            return False
        from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

        return any(parse_turn_attachment_ids(turn.payload) for turn in dialog.turns)

    @classmethod
    def attachment_ids_for_prior(
        cls,
        dialog: DialogTurnWindow | None,
        *,
        prior_context: str | None,
        continuation_kind: ContinuationKind | str = "answer",
    ) -> tuple[tuple[UUID, ...], RehydrateSource]:
        """Resolve attachment UUIDs bound to the Continuity prior — never the «newest upload».

        Binding rules (055 — structural, no phrase lists):
        - ``answer``: a **user** turn carrying the ids may bind by needle. Otherwise the
          bind is the upload set of the user turn the last assistant answer directly
          follows, when the needle identifies that answer's own content: a follow-up
          continues the last answer, so its evidence turn is the file set — with two
          candidates a *per-file* choice would be a guess, the set is not. Strictly
          adjacent: an answer preceded by a text-only user turn binds nothing, so an
          older unrelated upload is never resurrected (cross-turn leak). The last safe
          case stays a **single-file thread** — there is no other file to bind
          (P0 sticky-context contract).
        - ``format``: the prior *is* the assistant answer being transformed. First the
          assistant turn that the excerpt identifies; when the excerpt is a paraphrase
          and identifies no turn, the last-resort bind is the answer the request
          immediately follows (positional, thread-scoped ids only).
          Foreign / stale ids are rejected downstream by thread-scoped resolution.
        Session pending is never a bind source for either kind.
        """
        if dialog is None or not dialog.turns:
            return (), "none"
        needle = (prior_context or "").strip()[:120]
        if not needle:
            return (), "none"
        if str(continuation_kind) == "format":
            bound = _ids_before_assistant_containing(dialog.turns, needle)
            if bound:
                return bound, "message_binding"
            last_answer = _ids_from_last_assistant_uploads(dialog.turns)
            if last_answer:
                sticky = _prefer_last_mentioned(dialog.turns, last_answer)
                return sticky, "message_binding"
            return (), "none"
        user_ids = _ids_from_user_turn_containing(dialog.turns, needle)
        if user_ids:
            return user_ids, "user_prior"
        answer_ids = _ids_from_continued_answer_uploads(dialog.turns, needle=needle)
        if answer_ids:
            return answer_ids, "message_binding"
        only_file = _single_thread_attachment(dialog.turns)
        if only_file:
            return only_file, "message_binding"
        return (), "none"


def _ids_from_user_turn_containing(
    turns: tuple[DialogTurn, ...],
    needle: str,
) -> tuple[UUID, ...]:
    """Most recent user turn containing needle and carrying attachment payload ids."""
    from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

    for idx in range(len(turns) - 1, -1, -1):
        turn = turns[idx]
        if turn.role != "user":
            continue
        if needle not in turn.content:
            continue
        ids = parse_turn_attachment_ids(turn.payload)
        if ids:
            return ids
    return ()


def _user_attachment_ids_before(
    turns: tuple[DialogTurn, ...],
    before_idx: int,
) -> tuple[UUID, ...]:
    from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

    for j in range(before_idx - 1, -1, -1):
        turn = turns[j]
        if turn.role != "user":
            continue
        ids = parse_turn_attachment_ids(turn.payload)
        if ids:
            return ids
    return ()


def _ids_from_continued_answer_uploads(
    turns: tuple[DialogTurn, ...],
    *,
    needle: str,
) -> tuple[UUID, ...]:
    """Uploads of the user turn the last assistant answer directly follows.

    ``answer`` continues the last answer, so when the Continuity needle identifies
    that answer's content, its upload set is the evidence being continued — keeping
    a multi-file thread bound instead of dropping to no fence. Strictly adjacent:
    a text-only user turn before the answer binds nothing (no stale resurrection),
    and a needle matching an *older* answer binds nothing either (that answer is not
    the one the follow-up continues).
    """
    from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

    for idx in range(len(turns) - 1, -1, -1):
        if turns[idx].role != "assistant":
            continue
        if needle not in turns[idx].content:
            return ()
        if idx == 0 or turns[idx - 1].role != "user":
            return ()
        return parse_turn_attachment_ids(turns[idx - 1].payload)
    return ()


def _ids_from_last_assistant_uploads(
    turns: tuple[DialogTurn, ...],
) -> tuple[UUID, ...]:
    """Uploads of the user turn that produced the last assistant answer.

    Last-resort ``format`` bind, used only when the excerpt identifies no assistant
    turn (LLM paraphrase). Positional, never pending; foreign ids are filtered
    downstream by thread-scoped resolution.
    """
    for idx in range(len(turns) - 1, -1, -1):
        if turns[idx].role == "assistant":
            return _user_attachment_ids_before(turns, idx)
    return ()


def _prefer_last_mentioned(
    turns: tuple[DialogTurn, ...],
    candidate_ids: tuple[UUID, ...],
) -> tuple[UUID, ...]:
    """When several uploads fence a format turn, stick to the last uniquely named file.

    Alive: two contracts + «про второй» then «а подробнее» must not remint a choice
    over the whole set — the named file is the sticky referent.
    """
    if len(candidate_ids) < 2:
        return candidate_ids
    from palatium_ai.domain.memory.turns import ATTACHMENT_NAMES_PAYLOAD_KEY, parse_turn_attachment_ids
    from palatium_ai.domain.policies.file_reference import FileRefCandidate, last_mentioned_attachment_id

    id_to_name: dict[UUID, str] = {}
    for turn in turns:
        ids = parse_turn_attachment_ids(turn.payload)
        names_raw = turn.payload.get(ATTACHMENT_NAMES_PAYLOAD_KEY) if isinstance(turn.payload, dict) else None
        names = [str(n).strip() for n in names_raw] if isinstance(names_raw, (list, tuple)) else []
        for index, attachment_id in enumerate(ids):
            if attachment_id not in candidate_ids:
                continue
            if attachment_id in id_to_name:
                continue
            name = names[index] if index < len(names) and names[index] else str(attachment_id)
            id_to_name[attachment_id] = name
    if len(id_to_name) < 2:
        return candidate_ids
    candidates = tuple(
        FileRefCandidate(attachment_id=aid, filename=name) for aid, name in id_to_name.items() if aid in candidate_ids
    )
    user_texts = tuple(turn.content for turn in turns if turn.role == "user")
    mentioned = last_mentioned_attachment_id(candidates, user_texts)
    if mentioned is not None and mentioned in candidate_ids:
        return (mentioned,)
    return candidate_ids


def _single_thread_attachment(turns: tuple[DialogTurn, ...]) -> tuple[UUID, ...]:
    """The thread's only uploaded file, when it has exactly one.

    P0 sticky-context contract: an ``answer`` follow-up must not lose the file it is
    about. With a single candidate the choice is unambiguous, so a paraphrase of the
    prior answer is enough — there is no other file the fence could pick. Two or more
    candidates keep the strict user-turn bind, because a paraphrase cannot tell the
    answer's source from a file merely mentioned in it (cross-turn leak).
    """
    from palatium_ai.domain.memory.turns import parse_turn_attachment_ids

    distinct: set[UUID] = set()
    for turn in turns:
        distinct.update(parse_turn_attachment_ids(turn.payload))
        if len(distinct) > 1:
            return ()
    return tuple(distinct) if len(distinct) == 1 else ()


def _ids_before_assistant_containing(
    turns: tuple[DialogTurn, ...],
    needle: str,
) -> tuple[UUID, ...]:
    """Uploads from the user turn that produced the assistant content matching needle."""
    for idx in range(len(turns) - 1, -1, -1):
        turn = turns[idx]
        if turn.role != "assistant" or needle not in turn.content:
            continue
        return _user_attachment_ids_before(turns, idx)
    return ()
