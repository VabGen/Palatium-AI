# src/palatium_ai/domain/memory/turns.py

"""Упорядоченные реплики диалога (transcript, не long-term memory)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

DialogRole = Literal["user", "assistant", "system"]

# L2 payload key: UUID refs only (no OCR dump — 065 budget). Super Brain SB1.
ATTACHMENT_IDS_PAYLOAD_KEY = "attachment_ids"
# Optional display names aligned with attachment_ids (UI hydrate / history shelf).
ATTACHMENT_NAMES_PAYLOAD_KEY = "attachment_names"


def parse_turn_attachment_ids(payload: dict[str, Any] | None) -> tuple[UUID, ...]:
    """Extract attachment UUID refs from a dialog turn payload."""
    if not isinstance(payload, dict):
        return ()
    raw = payload.get(ATTACHMENT_IDS_PAYLOAD_KEY)
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        return ()
    out: list[UUID] = []
    for part in parts:
        try:
            out.append(UUID(part))
        except ValueError:
            continue
    return tuple(out)


def attachment_ids_payload(
    attachment_ids: list[UUID] | tuple[UUID, ...],
    *,
    attachment_names: list[str] | tuple[str, ...] | None = None,
) -> dict[str, object]:
    """Build dialog turn payload fragment for attachment refs (+ optional filenames)."""
    payload: dict[str, object] = {ATTACHMENT_IDS_PAYLOAD_KEY: [str(aid) for aid in attachment_ids]}
    if attachment_names:
        names = [name.strip() for name in attachment_names if name and str(name).strip()]
        if names:
            payload[ATTACHMENT_NAMES_PAYLOAD_KEY] = names
    return payload


class DialogTurn(BaseModel):
    """Одна реплика в thread."""

    model_config = {"frozen": True}

    id: UUID | None = None
    thread_id: str = Field(min_length=1, max_length=128)
    role: DialogRole
    content: str = Field(min_length=1, max_length=50_000)
    payload: dict[str, Any] | None = None
    task_id: str | None = Field(default=None, max_length=128)
    seq: int = Field(ge=0, default=0)
    created_at: datetime | None = None


class DialogTurnWindow(BaseModel):
    """Последние K реплик для Contextualizer / packet (без dump всей истории)."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    turns: tuple[DialogTurn, ...] = ()
    limit: int = Field(default=12, ge=1, le=50)

    def latest_user_content(self) -> str | None:
        """Most recent non-empty user utterance (authoritative for revision)."""
        for turn in reversed(self.turns):
            if turn.role != "user":
                continue
            content = turn.content.strip()
            if content:
                return content
        return None

    def latest_assistant_content(self) -> str | None:
        """Most recent non-empty assistant answer — the question a short reply answers."""
        for turn in reversed(self.turns):
            if turn.role != "assistant":
                continue
            content = turn.content.strip()
            if content:
                return content
        return None

    def assistant_contents(self) -> tuple[str, ...]:
        """Every assistant answer in the window, oldest first (state of the phatic thread)."""
        return tuple(turn.content.strip() for turn in self.turns if turn.role == "assistant" and turn.content.strip())

    def answer_pairs(self) -> tuple[tuple[str, str], ...]:
        """(ask, answer) for every assistant answer in the window, oldest first.

        The repeat fuse needs the *pair*, not two parallel series: an answer can only be a
        repeat of the same ask when the ask that produced it is known. Pairing is positional
        (each answer belongs to the nearest user turn before it), so an admission inserted
        between two identical answers cannot reset the measurement — that reset was the
        «card → admission → card» oscillation (S2). An answer with no visible ask (window
        trimmed) gets ``""`` and can never match a real request.
        """
        pairs: list[tuple[str, str]] = []
        ask = ""
        for turn in self.turns:
            content = turn.content.strip()
            if turn.role == "user":
                if content:
                    ask = content
                continue
            if turn.role == "assistant" and content:
                pairs.append((ask, content))
        return tuple(pairs)

    def user_contents(self) -> tuple[str, ...]:
        """Every user utterance in the window, oldest first (repeat fuse input series)."""
        return tuple(turn.content.strip() for turn in self.turns if turn.role == "user" and turn.content.strip())


def user_speech_window(window: DialogTurnWindow | None) -> DialogTurnWindow | None:
    """Keep user turns only — continuity spine without assistant prose as evidence.

    Used when Continuity withholds trust on prior: the worker must still see that the
    thread has user asks (alive: no invented «новый диалог»), but must not inherit an
    earlier assistant answer about another file as this turn's task (055).
    """
    if window is None or not window.turns:
        return None
    user_turns = tuple(turn for turn in window.turns if turn.role == "user")
    if not user_turns:
        return None
    return window.model_copy(update={"turns": user_turns})
