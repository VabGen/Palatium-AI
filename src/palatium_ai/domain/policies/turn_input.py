# src/palatium_ai/domain/policies/turn_input.py

"""Turn-input rules: a turn needs words, and a document-sized ask needs a file.

Two fail-closed refusals live here because they decide the same thing — whether the
prose the caller sent may travel as prose at all:

* ``empty_turn_text`` (F27) — a message with no words left after the input boundary
  sanitised it. The API validates ``text`` as ``min_length=1``, which a space satisfies,
  and ``sanitize_user_text`` then removes invisible code points, so a message could reach
  the graph with nothing to classify: a paid LLM turn about nothing and a session named
  from it (F26). The client refused that case before sending (``error.emptyMessage``);
  the server had no such rule, so a non-UI caller was not checked.
* ``long_ask_needs_attachment`` — the ask is longer than prose may be and no file was
  attached to carry it. ``route_text_from_chat`` already says ``attach_text`` above
  ``AUTO_ATTACH_CHARS``, and the web composer converts a paste at exactly that boundary;
  the server only had the 32k schema cap, so 5k–32k of prose went straight into the graph,
  where the session goal (``TaskState.user_goal``, a 2k contract) could not hold it —
  graph preparation raised and the turn died with HTTP 500 (2026-12-07).

Three decisions live here rather than at a call site:

* **what counts as words** — the sanitised text must survive ``strip()``; a turn is a
  user message, and a message without characters is not one (I5: the dialog is a list of
  messages, and an empty body is not a message);
* **what may ride as prose** — at most ``AUTO_ATTACH_CHARS`` characters unless a file
  accompanies it; the long text itself is not rejected as content, it is rejected as a
  *carrier* (a document-sized text belongs in an attachment, not in the goal). The
  boundary is not restated here: ``route_text_from_chat`` decides, so prose and paste
  cannot disagree. Only an *explicitly attached* file lifts it — a thread file the ask
  merely names is not a carrier for the words typed into the field; the composer instead
  converts such a submit into its own file before sending (web ``shouldAttachOnSubmit``,
  the same boundary), so no name-guessing is needed here;
* **what a failure says** — each error carries a *machine reason*
  (``empty_turn_text`` / ``long_ask_needs_attachment``), never a sentence for the user.
  The localized copy lives in the client catalog, and F25 fixed the class of bug where a
  server string became the user's answer: the user-facing text has one owner.

Pure: no I/O, no locale, no logging.
"""

from __future__ import annotations

from palatium_ai.core.exceptions import PalatiumError
from palatium_ai.domain.attachments.parse_routing import route_text_from_chat
from palatium_ai.domain.attachments.policies import DEFAULT_ATTACHMENT_LIMITS

#: Closed vocabulary, safe as an API ``detail`` and as a metric/audit value: the client
#: maps exactly this token to localized copy.
EMPTY_TURN_TEXT = "empty_turn_text"

#: The ask is document-sized and arrived without a file (closed vocabulary, see above).
LONG_ASK_NEEDS_ATTACHMENT = "long_ask_needs_attachment"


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


class LongAskNeedsAttachmentError(PalatiumError):
    """The ask is longer than prose may be and no attached file carries it.

    Raised by the turn-input funnel before any side effect, so the turn leaves nothing
    behind: no session row, no budget, no graph. It is raised on the *carrier*, not on the
    content: the text is a document, and a document travels as an attachment — where the
    scanner, the injection gate and the citation anchors already apply.
    """

    def __init__(self) -> None:
        super().__init__(LONG_ASK_NEEDS_ATTACHMENT)


def require_ask_fits_prose_limit(
    text: str,
    *,
    attachment_count: int,
    max_attachment_bytes: int = DEFAULT_ATTACHMENT_LIMITS.max_size_bytes,
) -> str:
    """Return ``text`` when it may ride as prose, else raise.

    The *decision* is not made here: ``route_text_from_chat`` owns the paste/compose
    routing (it is the same policy the composer mirrors), so this function only turns its
    answer into a fail-closed refusal. A second threshold here would drift from the client
    silently — the class of bug that let 5 117 characters through while the composer was
    converting at 10 000.

    One attached file lifts the limit: the long text then accompanies a document that
    carries the payload, and the byte cap belongs to that attachment's own intake
    (``refuse_too_large`` is reachable only through the file path, never through prose).
    """
    if attachment_count > 0:
        return text
    decision = route_text_from_chat(text, max_attachment_bytes=max_attachment_bytes)
    if decision.route == "text_only":
        return text
    raise LongAskNeedsAttachmentError


__all__ = [
    "EMPTY_TURN_TEXT",
    "LONG_ASK_NEEDS_ATTACHMENT",
    "EmptyTurnInputError",
    "LongAskNeedsAttachmentError",
    "require_ask_fits_prose_limit",
    "require_turn_words",
]
