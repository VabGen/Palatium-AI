# src/palatium_ai/domain/policies/clarification_question.py

"""Is a clarify turn's "question" actually a question, or the user's own goal echoed back?

The live defect: the worker could not find a source, so it asked the user what they had
already asked — «какие условия оплаты в договоре?» came back as
«Уточните: какие условия оплаты в договоре?». The card was non-empty, so every
"never paint an empty card" gate passed, and the turn consumed a clarify slot without
asking anything new.

This is a *measurement*, not a phrase list: the question is an echo when almost every
content token it carries is already in the user's request. Token overlap is generic —
it has no language-specific templates, so a new phrasing cannot slip past it and a
legitimate narrowing question («за какой период — 2024 или 2025?») keeps enough new
tokens to survive.

Pure domain: no I/O, no LLM.
"""

from __future__ import annotations

import re

from typing import Final

#: Content tokens: letters/digits of the working alphabets, case-folded. Punctuation is
#: not meaning here, and «ё» folds to «е» so «ещё»/«еще» count as the same word.
_WORD = re.compile(r"[0-9a-zа-я]+", re.IGNORECASE)

#: A question whose content is ≥80% the ask's own words adds nothing the user must answer.
#: The threshold is a policy value, not a grader constant: below it a real narrowing
#: question (new period, new person, new document) survives with its new tokens.
ECHO_OVERLAP_THRESHOLD: Final[float] = 0.8


def _content_tokens(text: str) -> frozenset[str]:
    return frozenset(token.replace("ё", "е") for token in _WORD.findall((text or "").casefold()))


class ClarificationQuestionPolicy:
    """Pure policy over the worker's question and the user's own request."""

    @staticmethod
    def is_goal_echo(question: str, user_text: str) -> bool:
        """True when the question reuses the ask instead of narrowing it.

        Empty input is not an echo: "there is no question" is a different defect, handled
        by the caller's fail-closed path.
        """
        asked = _content_tokens(question)
        goal = _content_tokens(user_text)
        if not asked or not goal:
            return False
        return len(asked & goal) / len(asked) >= ECHO_OVERLAP_THRESHOLD


__all__ = ["ECHO_OVERLAP_THRESHOLD", "ClarificationQuestionPolicy"]
