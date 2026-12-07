# src/palatium_ai/domain/policies/elliptical_move.py

"""Canonical rewrite for a single-token shared-activity contribution.

Live defect (2026-12-01): Contextualizer rewrote «Астрахань» into
«назови город, который следует за Астраханью… на букву ь». That invents a
matching constraint from the *user's* token (often impossible) and frames the
writer to produce after the user as if the token were not already their move —
the Formatter then echoed the token or refused.

Contract (same wording as Contextualizer examples, no scenario tables): the user
already contributed the token; the rewrite must ask for the *assistant's* next
contribution under rules already stated in the dialog / prior turn.
"""

from __future__ import annotations

from palatium_ai.domain.memory.contextualizer import ContinuationKind

#: Same bounds as SpokenEchoPolicy / RewriteCoverage elliptical asks.
_MAX_CHARS = 40
_EDGE = " \t\r\n.,!;:…«»\"'`„“”"


class EllipticalMovePolicy:
    """Pure policy: single-token prior-bound moves get a canonical rewrite."""

    @classmethod
    def is_single_token_contribution(cls, user_text: str) -> bool:
        """True when the ask is one token with no ``?`` (bare move / «продолжай»)."""
        _ = cls
        ask = (user_text or "").strip().strip(_EDGE)
        if not ask or len(ask) > _MAX_CHARS:
            return False
        if "?" in ask or "\uff1f" in ask:
            return False
        return len(ask.split()) == 1

    @classmethod
    def canonical_move_rewrite(cls, user_text: str) -> str:
        """Ask for the assistant's next contribution; keep the user's token as given."""
        token = (user_text or "").strip().strip(_EDGE)
        if not token:
            return (
                "продолжи текущую совместную активность: сделай свой следующий вклад, "
                "соблюдая правила и ограничение следующего шага, уже названные в диалоге"
            )
        return (
            f"следующий ход в текущей активности: пользователь внёс {token}; "
            "ответь своим следующим вкладом, соблюдая правила из диалога и ограничение, "
            "которое задаёт предыдущий ход"
        )

    @classmethod
    def needs_canonical_rewrite(
        cls,
        *,
        user_text: str,
        continuation_kind: ContinuationKind | str,
        refers_to_prior: bool,
    ) -> bool:
        """True when a prior-bound answer must not keep a free-form model rewrite."""
        if continuation_kind != "answer" or not refers_to_prior:
            return False
        return cls.is_single_token_contribution(user_text)


__all__ = ["EllipticalMovePolicy"]
