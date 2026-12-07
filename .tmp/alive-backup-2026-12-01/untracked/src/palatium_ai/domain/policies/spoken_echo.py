# src/palatium_ai/domain/policies/spoken_echo.py

"""Structural defects of a prior-bound spoken move (echo / lecture instead of a turn).

Live defects (2026-12-01):

* bare echo — the writer answered with the user's token alone («Астрахань.»);
* lecture — a short elliptical ask got an encyclopedia dump about the token / rule
  instead of the writer's own next contribution.

Both are properties of (user_text, answer) length/identity — no scenario phrase list,
no locale tables, no game engine.
"""

from __future__ import annotations

import re

#: Strip edge punctuation the writer often appends to a one-token move.
_EDGE = " \t\r\n.,!;:…«»\"'`„“”"

#: A shared-activity move ask is short by construction (same bound as slot values).
_MAX_MOVE_ASK_CHARS = 40
_MAX_MOVE_ASK_WORDS = 3
#: Spoken reply budget for a short elliptical ask: one or two short sentences.
#: Above this the writer lectured instead of taking its turn (alive soft-sign dump
#: was ~220 chars with no next token).
_MAX_SPOKEN_MOVE_CHARS = 160

_WORD_SPLIT = re.compile(r"\s+")


def _normalize_token(text: str) -> str:
    return _WORD_SPLIT.sub(" ", (text or "").strip().strip(_EDGE)).casefold()


class SpokenEchoPolicy:
    """Pure policy: did the spoken reply abandon the shared-activity move shape?"""

    @classmethod
    def is_bare_echo(cls, *, user_text: str, answer: str) -> bool:
        """True when ``answer`` is the ask with optional trailing punctuation only."""
        _ = cls
        ask = _normalize_token(user_text)
        reply = _normalize_token(answer)
        if not ask or not reply:
            return False
        if len(ask) > _MAX_MOVE_ASK_CHARS or len(reply) > _MAX_MOVE_ASK_CHARS:
            return False
        if len(ask.split()) > _MAX_MOVE_ASK_WORDS or len(reply.split()) > _MAX_MOVE_ASK_WORDS:
            return False
        return ask == reply

    @classmethod
    def is_lecture_instead_of_move(cls, *, user_text: str, answer: str) -> bool:
        """True when a short elliptical ask got a long dump instead of a short move."""
        _ = cls
        ask = (user_text or "").strip()
        reply = (answer or "").strip()
        if not ask or not reply:
            return False
        if len(ask) > _MAX_MOVE_ASK_CHARS or len(ask.split()) > _MAX_MOVE_ASK_WORDS:
            return False
        return len(reply) > _MAX_SPOKEN_MOVE_CHARS

    @classmethod
    def needs_move_repair(cls, *, user_text: str, answer: str) -> bool:
        """True when the reply must be repaired into a real next contribution."""
        return cls.is_bare_echo(user_text=user_text, answer=answer) or cls.is_lecture_instead_of_move(
            user_text=user_text, answer=answer
        )

    @classmethod
    def bare_echo_refusal_markdown(cls) -> str:
        """Ship when repair still equals the ask — never invent the next token.

        English chrome (same as Formatter repair prompts); locale repair rewrites.
        No scenario tables: admit the shape failure and invite a next-step cue.
        """
        _ = cls
        return (
            "I won't repeat your move. State the next-step constraint "
            "(or say continue) and I'll take my turn."
        )


__all__ = ["SpokenEchoPolicy"]
