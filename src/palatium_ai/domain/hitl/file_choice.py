# src/palatium_ai/domain/hitl/file_choice.py

"""Clickable file-choice card for an ambiguous thread-file re-read (020, 055, 070).

When the reference resolver refuses to guess which thread file the user meant, the
refusal is upgraded to a card whose options are the files the thread actually holds
(``AttachmentRepositoryPort.list_for_thread``). Options are never LLM-invented.

The action id is a server-owned ordinal, not an attachment UUID: ids stay behind the
owner-scoped repository and the resume path maps the pick back by *name*. That keeps
the card free of internal identifiers (the same leak class ``InternalVocabularyPolicy``
guards) while remaining deterministic.
"""

from __future__ import annotations

import json

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.domain.content import ActionSelectionMode, ActionSpec

#: Server-owned namespace for picked-file actions (never a raw attachment id).
FILE_CHOICE_ACTION_PREFIX = "filesel_"
#: Explicit "use the whole set" option. Resume maps to every ``filesel_N`` id stored
#: in the mint-time session map (card candidates), not a sticky re-resolve.
ALL_FILES_ACTION_ID = f"{FILE_CHOICE_ACTION_PREFIX}all"
#: Session context key: JSON object ``{filesel_N: attachment_uuid, ...}`` written at mint.
HITL_FILE_CHOICE_MAP_KEY = "hitl_file_choice_map"
#: Session flag: unanswered pending choice dismissed this turn → show callout (count as str).
HITL_FILE_CHOICE_DISMISSED_N_KEY = "hitl_file_choice_dismissed_n"
#: Session flag: unanswered pending choice still file-engaged → keep + re-mint card (``"1"``).
HITL_FILE_CHOICE_REOFFER_KEY = "hitl_file_choice_reoffer"
#: Session flag: phatic turn deferred the open question — keep pending, no remint/dismiss (``"1"``).
HITL_FILE_CHOICE_HOLD_KEY = "hitl_file_choice_hold"
#: Session: consecutive reoffer count while the card stays unanswered (decimal str).
HITL_FILE_CHOICE_REOFFER_COUNT_KEY = "hitl_file_choice_reoffer_count"
#: Session: ISO-8601 UTC when the open question was last deferred (TTL clock).
HITL_FILE_CHOICE_HOLD_SINCE_KEY = "hitl_file_choice_hold_since"
#: Session: why ``DISMISSED_N`` was set — ``new_topic`` | ``reoffer_cap`` | ``defer_ttl``.
HITL_FILE_CHOICE_DISMISS_REASON_KEY = "hitl_file_choice_dismiss_reason"
#: Explicit empty selection — confirm with zero toggles (multi-select only).
NONE_FILES_ACTION_ID = f"{FILE_CHOICE_ACTION_PREFIX}none"
#: Dismiss the card without a selection (cancel).
CANCEL_FILES_ACTION_ID = f"{FILE_CHOICE_ACTION_PREFIX}cancel"
#: Options shown on the card stay scannable; the plain refusal text keeps what does not fit.
MAX_FILE_CHOICE_OPTIONS = 8
#: Hard cap on attachment ids passed to the worker from a multi-select confirm.
MAX_MULTI_SELECT_ATTACHMENTS = MAX_FILE_CHOICE_OPTIONS
_FILE_CHOICE_NAME_MAX_CHARS = 200
#: Minimum options for a card — one candidate is resolved without asking.
_MIN_OPTIONS = 2


class _ActionView(Protocol):
    """The part of an action/card option this policy reads (ActionSpec or HITLOption).

    Read-only properties: both sources are frozen models, and a writable attribute on
    the protocol would exclude them.
    """

    @property
    def action_id(self) -> str:
        """Server-owned id (``filesel_<ordinal>`` for a file option)."""
        ...

    @property
    def label(self) -> str:
        """Human-facing text the user sees on the button."""
        ...


class PendingFileChoice(BaseModel):
    """The card the assistant is waiting on: which files, in the order it showed them.

    Stored in ``TurnState`` so the *next* turn knows the question is still open and can
    accept a worded answer (``PendingFileChoicePolicy``). It carries only what the user
    already sees — display names in card order — never attachment ids: the id is looked
    up in the owner-scoped registry when (and if) the user picks one. That is what makes
    an expired card harmless (no stale id is ever read) and keeps internal identifiers
    out of persisted state the model can reach (020).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Display names in the order the card rendered them (``filesel_1`` …).
    names: tuple[str, ...] = Field(min_length=_MIN_OPTIONS, max_length=MAX_FILE_CHOICE_OPTIONS)
    #: Card UI mode: ``multiple`` lets the user confirm a subset of names.
    selection_mode: ActionSelectionMode = "single"

    @model_validator(mode="after")
    def _distinct(self) -> PendingFileChoice:
        """Two identical names are one option: the card deduplicates before minting."""
        if len({name.strip().casefold() for name in self.names}) != len(self.names):
            raise ValueError("pending file choice содержит дубликаты имён")
        if any(not name.strip() for name in self.names):
            raise ValueError("pending file choice содержит пустое имя")
        return self


class FileChoiceCardPolicy:
    """Pure: candidate filenames → card actions, framing and resume recognition."""

    @staticmethod
    def distinct_names(
        names: Sequence[str],
        *,
        limit: int = MAX_FILE_CHOICE_OPTIONS,
    ) -> tuple[str, ...]:
        """Deduplicate (case-insensitive) and cap display names, preserving order."""
        seen: list[str] = []
        keys: set[str] = set()
        capped = max(1, limit)
        for raw in names:
            name = " ".join((raw or "").split())[:_FILE_CHOICE_NAME_MAX_CHARS]
            if not name:
                continue
            key = name.casefold()
            if key in keys:
                continue
            keys.add(key)
            seen.append(name)
            if len(seen) >= capped:
                break
        return tuple(seen)

    @classmethod
    def mintable(cls, names: Sequence[str]) -> bool:
        """A card needs at least two distinct files — one candidate is not ambiguous."""
        return len(cls.distinct_names(names)) >= _MIN_OPTIONS

    @classmethod
    def build_actions(
        cls,
        names: Sequence[str],
        *,
        include_all: bool = False,
        selection_mode: ActionSelectionMode = "single",
    ) -> tuple[ActionSpec, ...]:
        """One action per distinct file; label is the user's own filename.

        ``include_all`` appends an explicit whole-set option (current-upload turns
        where "по всем файлам" is a legitimate answer to the ambiguity card).
        ``selection_mode=multiple`` marks individual file options as toggles so the
        UI can confirm a subset; ``filesel_all`` stays single-click. Multi-select also
        adds ``filesel_none`` (confirm zero files) and ``filesel_cancel`` (dismiss).
        """
        distinct = cls.distinct_names(names)
        multi = selection_mode == "multiple" and len(distinct) >= _MIN_OPTIONS
        file_mode: ActionSelectionMode = "multiple" if multi else "single"
        actions = [
            ActionSpec(
                action_id=f"{FILE_CHOICE_ACTION_PREFIX}{index}",
                label=name,
                kind="custom",
                style="primary" if index == 1 else "secondary",
                selection_mode=file_mode,
            )
            for index, name in enumerate(distinct, start=1)
        ]
        if include_all and distinct:
            actions.append(
                ActionSpec(
                    action_id=ALL_FILES_ACTION_ID,
                    label="Все файлы",
                    kind="custom",
                    style="secondary",
                    selection_mode="single",
                )
            )
        if multi:
            actions.append(
                ActionSpec(
                    action_id=NONE_FILES_ACTION_ID,
                    label="Без файлов",
                    kind="dismiss",
                    style="secondary",
                    selection_mode="single",
                )
            )
            actions.append(
                ActionSpec(
                    action_id=CANCEL_FILES_ACTION_ID,
                    label="Отмена",
                    kind="dismiss",
                    style="secondary",
                    selection_mode="single",
                )
            )
        return tuple(actions)

    @staticmethod
    def is_file_choice(action_id: str) -> bool:
        """True for an id this policy minted (``filesel_<ordinal>`` / control actions)."""
        cleaned = (action_id or "").strip()
        if cleaned in {ALL_FILES_ACTION_ID, NONE_FILES_ACTION_ID, CANCEL_FILES_ACTION_ID}:
            return True
        if not cleaned.startswith(FILE_CHOICE_ACTION_PREFIX):
            return False
        ordinal = cleaned[len(FILE_CHOICE_ACTION_PREFIX) :]
        return ordinal.isdigit() and int(ordinal) >= 1

    @staticmethod
    def is_all_files(action_id: str) -> bool:
        """True for the explicit whole-set option (never a filename)."""
        return (action_id or "").strip() == ALL_FILES_ACTION_ID

    @staticmethod
    def is_none_selected(action_id: str) -> bool:
        """True for the explicit empty multi-select confirm."""
        return (action_id or "").strip() == NONE_FILES_ACTION_ID

    @staticmethod
    def is_cancel(action_id: str) -> bool:
        """True for dismiss/cancel of the file-choice card."""
        return (action_id or "").strip() == CANCEL_FILES_ACTION_ID

    @classmethod
    def pending_from_actions(cls, actions: Sequence[_ActionView]) -> PendingFileChoice | None:
        """The open question after minting ``actions`` — ``None`` when no card asked.

        Read from the *rendered* actions, not from the resolution that produced them:
        the pending question and the buttons the user sees must be the same list in the
        same order, or «второй» would point at a file the card never showed (055).
        """
        picked: list[tuple[int, str]] = []
        for action in actions:
            action_id = action.action_id
            if not cls.is_file_choice(action_id):
                continue
            if cls.is_all_files(action_id) or cls.is_none_selected(action_id) or cls.is_cancel(action_id):
                continue
            ordinal = action_id[len(FILE_CHOICE_ACTION_PREFIX) :]
            if not ordinal.isdigit():
                continue
            picked.append((int(ordinal), action.label))
        if len(picked) < _MIN_OPTIONS:
            return None
        ordered = cls.distinct_names([label for _ordinal, label in sorted(picked, key=lambda item: item[0])])
        if len(ordered) < _MIN_OPTIONS:
            return None
        multi = any(
            getattr(action, "selection_mode", "single") == "multiple"
            for action in actions
            if cls.is_file_choice(action.action_id)
            and not cls.is_all_files(action.action_id)
            and not cls.is_none_selected(action.action_id)
            and not cls.is_cancel(action.action_id)
        )
        mode: ActionSelectionMode = "multiple" if multi else "single"
        return PendingFileChoice(names=ordered, selection_mode=mode)

    @staticmethod
    def framing(count: int, *, selection_mode: ActionSelectionMode = "single") -> str:
        """User-facing lead-in; names live on the actions, never internal keys."""
        if selection_mode == "multiple":
            return f"В этом диалоге несколько файлов ({count}). Отметьте один или несколько и подтвердите выбор."
        return f"В этом диалоге несколько файлов ({count}). Выберите, какой именно нужно перечитать."

    @staticmethod
    def card_title(*, selection_mode: ActionSelectionMode = "single") -> str:
        return "Выберите файлы" if selection_mode == "multiple" else "Выберите файл"

    @classmethod
    def cap_attachment_ids[T](cls, ids: Sequence[T]) -> tuple[T, ...]:
        """Fail-closed budget: never send more fences than the card can show."""
        _ = cls
        return tuple(ids[:MAX_MULTI_SELECT_ATTACHMENTS])

    @classmethod
    def file_option_count(cls, actions: Sequence[_ActionView]) -> int:
        """How many real file buttons the card shows (excludes all/none/cancel)."""
        return sum(
            1
            for action in actions
            if cls.is_file_choice(action.action_id)
            and not cls.is_all_files(action.action_id)
            and not cls.is_none_selected(action.action_id)
            and not cls.is_cancel(action.action_id)
        )

    @staticmethod
    def serialize_choice_map(mapping: Mapping[str, UUID]) -> str:
        """Persist mint-time ``filesel_N → attachment_id`` for the resume path."""
        return json.dumps({key: str(value) for key, value in mapping.items()}, ensure_ascii=False)

    @staticmethod
    def parse_choice_map(raw: object) -> dict[str, UUID]:
        """Load the mint map; malformed / empty → empty dict (fail-closed)."""
        if raw is None:
            return {}
        if isinstance(raw, dict):
            payload = raw
        elif isinstance(raw, str) and raw.strip():
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError:
                return {}
            if not isinstance(loaded, dict):
                return {}
            payload = loaded
        else:
            return {}
        out: dict[str, UUID] = {}
        for key, value in payload.items():
            action_id = str(key).strip()
            if not action_id.startswith(FILE_CHOICE_ACTION_PREFIX):
                continue
            ordinal = action_id[len(FILE_CHOICE_ACTION_PREFIX) :]
            if not ordinal.isdigit():
                continue
            try:
                out[action_id] = UUID(str(value))
            except TypeError, ValueError:
                continue
        return out

    @classmethod
    def ordered_map_ids(
        cls,
        mapping: Mapping[str, UUID],
        *,
        action_ids: Sequence[str] | None = None,
    ) -> list[UUID]:
        """Attachment ids in card ordinal order (or only the selected action ids)."""
        if action_ids is None:
            keys = sorted(
                (key for key in mapping if cls.is_file_choice(key) and not cls.is_all_files(key)),
                key=lambda item: int(item[len(FILE_CHOICE_ACTION_PREFIX) :]),
            )
        else:
            keys = [key for key in action_ids if key in mapping and cls.is_file_choice(key) and not cls.is_all_files(key)]
        seen: list[UUID] = []
        for key in keys:
            attachment_id = mapping[key]
            if attachment_id not in seen:
                seen.append(attachment_id)
        return seen


__all__ = [
    "ALL_FILES_ACTION_ID",
    "CANCEL_FILES_ACTION_ID",
    "FILE_CHOICE_ACTION_PREFIX",
    "HITL_FILE_CHOICE_DISMISSED_N_KEY",
    "HITL_FILE_CHOICE_DISMISS_REASON_KEY",
    "HITL_FILE_CHOICE_HOLD_KEY",
    "HITL_FILE_CHOICE_HOLD_SINCE_KEY",
    "HITL_FILE_CHOICE_MAP_KEY",
    "HITL_FILE_CHOICE_REOFFER_COUNT_KEY",
    "HITL_FILE_CHOICE_REOFFER_KEY",
    "MAX_FILE_CHOICE_OPTIONS",
    "MAX_MULTI_SELECT_ATTACHMENTS",
    "NONE_FILES_ACTION_ID",
    "FileChoiceCardPolicy",
    "PendingFileChoice",
]
