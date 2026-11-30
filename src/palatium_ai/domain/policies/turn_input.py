# src/palatium_ai/domain/policies/turn_input.py

"""A turn needs words: the one fail-closed rule for a message that carries none (F27).

The API validates ``text`` as ``min_length=1``, which a space satisfies, and the input
boundary (``sanitize_user_text``) then removes invisible code points — so a message can
arrive at the graph with nothing left to classify. The client already refuses that case
before sending (``web/src/api/client.ts`` — ``error.emptyMessage``); the server had no
such rule, so a non-UI caller or a whitespace-only message was a paid LLM turn about
nothing, and the session got a title derived from it (F26).

Two decisions live here rather than at a call site:

* **what counts as words** — the sanitised text must survive ``strip()``; a turn is a
  user message, and a message without characters is not one (I5: the dialog is a list of
  messages, and an empty body is not a message);
* **what the failure says** — the error carries a *machine reason*
  (``empty_turn_text``), never a sentence for the user. The localized copy already
  exists in the client catalog (``error.emptyMessage``), and F25 fixed the class of bug
  where a server string became the user's answer: the user-facing text has one owner.

Pure: no I/O, no locale, no logging.
"""

from __future__ import annotations

from palatium_ai.core.exceptions import PalatiumError

#: Closed vocabulary, safe as an API ``detail`` and as a metric/audit value: the client
#: maps exactly this token to localized copy.
EMPTY_TURN_TEXT = "empty_turn_text"


class EmptyTurnInputError(PalatiumError):
    """The user message had no words left after the input boundary sanitised it.

    Raised by the turn-input funnel (``sanitize_turn_text``) before any side effect:
    nothing was stored, no session was touched, no token was spent.
    """

    def __init__(self) -> None:
        super().__init__(EMPTY_TURN_TEXT)


def require_turn_words(text: str) -> str:
    """Return ``text`` unchanged when it carries words, else raise.

    The argument is the *sanitised* text, so invisible code points the input boundary
    removes are already gone; what remains must have at least one non-whitespace
    character. Returning the value keeps the caller a single expression
    (``text = require_turn_words(sanitize_user_text(text))``) and leaves the string
    untouched — the person's words are not rewritten to make them printable (I3).
    """
    if not text.strip():
        raise EmptyTurnInputError
    return text


__all__ = [
    "EMPTY_TURN_TEXT",
    "EmptyTurnInputError",
    "require_turn_words",
]
