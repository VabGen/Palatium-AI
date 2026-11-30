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

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.domain.content import ActionSpec

#: Server-owned namespace for picked-file actions (never a raw attachment id).
FILE_CHOICE_ACTION_PREFIX = "filesel_"
#: Explicit "use the whole set" option. It carries no id: the resume path re-fences
#: the turn's own uploads from the session (never the thread's older files).
ALL_FILES_ACTION_ID = f"{FILE_CHOICE_ACTION_PREFIX}all"
#: Options shown on the card stay scannable; the plain refusal text keeps what does not fit.
MAX_FILE_CHOICE_OPTIONS = 8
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
    ) -> tuple[ActionSpec, ...]:
        """One action per distinct file; label is the user's own filename.

        ``include_all`` appends an explicit whole-set option (current-upload turns
        where "по всем файлам" is a legitimate answer to the ambiguity card).
        """
        distinct = cls.distinct_names(names)
        actions = [
            ActionSpec(
                action_id=f"{FILE_CHOICE_ACTION_PREFIX}{index}",
                label=name,
                kind="custom",
                style="primary" if index == 1 else "secondary",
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
                )
            )
        return tuple(actions)

    @staticmethod
    def is_file_choice(action_id: str) -> bool:
        """True for an id this policy minted (``filesel_<ordinal>`` / ``filesel_all``)."""
        cleaned = (action_id or "").strip()
        if cleaned == ALL_FILES_ACTION_ID:
            return True
        if not cleaned.startswith(FILE_CHOICE_ACTION_PREFIX):
            return False
        ordinal = cleaned[len(FILE_CHOICE_ACTION_PREFIX) :]
        return ordinal.isdigit() and int(ordinal) >= 1

    @staticmethod
    def is_all_files(action_id: str) -> bool:
        """True for the explicit whole-set option (never a filename)."""
        return (action_id or "").strip() == ALL_FILES_ACTION_ID

    @classmethod
    def pending_from_actions(cls, actions: Sequence[_ActionView]) -> PendingFileChoice | None:
        """The open question after minting ``actions`` — ``None`` when no card asked.

        Read from the *rendered* actions, not from the resolution that produced them:
        the pending question and the buttons the user sees must be the same list in the
        same order, or «второй» would point at a file the card never showed (055).
        """
        picked = [
            (int(action.action_id[len(FILE_CHOICE_ACTION_PREFIX) :]), action.label)
            for action in actions
            if cls.is_file_choice(action.action_id) and not cls.is_all_files(action.action_id)
        ]
        if len(picked) < _MIN_OPTIONS:
            return None
        ordered = cls.distinct_names([label for _ordinal, label in sorted(picked, key=lambda item: item[0])])
        if len(ordered) < _MIN_OPTIONS:
            return None
        return PendingFileChoice(names=ordered)

    @staticmethod
    def framing(count: int) -> str:
        """User-facing lead-in; names live on the actions, never internal keys."""
        return f"В этом диалоге несколько файлов ({count}). Выберите, какой именно нужно перечитать."

    @staticmethod
    def card_title() -> str:
        return "Выберите файл"


__all__ = [
    "ALL_FILES_ACTION_ID",
    "FILE_CHOICE_ACTION_PREFIX",
    "MAX_FILE_CHOICE_OPTIONS",
    "FileChoiceCardPolicy",
    "PendingFileChoice",
]
