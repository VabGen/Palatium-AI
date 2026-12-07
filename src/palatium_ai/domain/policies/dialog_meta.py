# src/palatium_ai/domain/policies/dialog_meta.py

"""Dialog-meta asks («о чём я тебя спрашивал») — answer from user turns only.

Pure policy: detect the ask class and extractive-list prior user asks. No fence,
no LLM paraphrase, no invented topics (alive 2026-12-03).
"""

from __future__ import annotations

import re

from typing import Final

from palatium_ai.domain.memory.turns import DialogTurnWindow

#: Structural meta deixis: first/second person + ask/dialog stem (closed class).
_META_PERSON: Final[frozenset[str]] = frozenset(
    {
        "я",
        "меня",
        "мне",
        "мой",
        "моя",
        "моё",
        "мое",
        "мои",
        "ты",
        "тебя",
        "тебе",
        "вы",
        "вас",
        "вам",
        "i",
        "me",
        "my",
        "you",
        "your",
    }
)
#: Stems that name the *dialog/ask itself* — not «я просил тезисный анализ» (content).
_META_ASK_STEMS: Final[frozenset[str]] = frozenset(
    {
        "спрашивал",
        "спрашивала",
        "спрашивали",
        "спросил",
        "спросила",
        "спросили",
        "вопрос",
        "вопроса",
        "вопросы",
        "история",
        "истории",
        "диалог",
        "диалога",
        "беседа",
        "беседы",
        "asked",
        "question",
        "questions",
        "conversation",
        "dialog",
        "dialogue",
        "history",
    }
)
_TOKEN_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)


class DialogMetaPolicy:
    """Pure: dialog-about-dialog asks → extractive user-turn list."""

    @classmethod
    def is_dialog_meta_ask(cls, user_text: str | None) -> bool:
        """True when the ask is about prior questions / the dialog itself."""
        _ = cls
        tokens = _TOKEN_RE.findall((user_text or "").casefold())
        if not tokens:
            return False
        has_person = any(tok in _META_PERSON for tok in tokens)
        has_ask = any(tok in _META_ASK_STEMS for tok in tokens)
        return has_person and has_ask

    @classmethod
    def user_ask_lines(cls, dialog: DialogTurnWindow | None, *, limit: int = 12) -> tuple[str, ...]:
        """Prior user turns as plain lines (newest-first capped), excluding envelopes."""
        _ = cls
        from palatium_ai.core.prompting.fences import contains_envelope_marker

        if dialog is None or not dialog.turns:
            return ()
        lines: list[str] = []
        for turn in dialog.turns:
            if turn.role != "user":
                continue
            text = " ".join((turn.content or "").split())
            if not text or contains_envelope_marker(text):
                continue
            lines.append(text)
        if limit > 0:
            lines = lines[-limit:]
        return tuple(lines)

    @classmethod
    def extractive_answer(cls, dialog: DialogTurnWindow | None, *, locale: str = "ru-RU") -> str:
        """Honest list of what the user asked — or an empty-dialog notice."""
        asks = cls.user_ask_lines(dialog)
        lang = (locale or "ru-RU").strip().lower()
        if not asks:
            if lang.startswith("en"):
                return "There are no earlier questions from you in this thread yet."
            if lang.startswith("uk"):
                return "У цій гілці ще немає ваших попередніх запитань."
            return "В этой ветке пока нет ваших предыдущих вопросов."
        if lang.startswith("en"):
            header = "You asked me:"
        elif lang.startswith("uk"):
            header = "Ви запитували мене:"
        else:
            header = "Вы спрашивали меня:"
        body = "\n".join(f"{index}. {ask}" for index, ask in enumerate(asks, start=1))
        return f"{header}\n{body}"
