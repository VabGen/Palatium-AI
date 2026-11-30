# src/palatium_ai/domain/policies/hitl_markup.py

"""``<hitl-*>`` is our protocol notation, never answer text (V1, 055).

The Formatter model writes HITL controls as XML inside its answer; the parser mints
``actions[]`` from that grammar and removes the tag from the text. Every other reader
of the same text — the legacy preview, the typed ``block_delta`` frames, the finished
document, the persisted transcript, a fact echoed back from memory — must therefore
treat a tag as notation too: printing it shows the user our grammar, and any carrier
that keeps it disagrees with the carrier that drops it (050: one rule, one owner).

The grammar lives here, in the domain, because it is *not* a Formatter detail:

* the parser mints actions from it (``formatter/markdown_parser``),
* the stream boundary holds a truncated tag across chunks (``formatter/icon_sanitizer``),
* the last user-facing boundary strips it from a finished document
  (``formatter/parsing.align_formatter_meta``),
* and a profile value read from memory is refused if it would print the grammar
  (``domain/memory/profile_facts._safe_display_value``).

Keeping the three regexes in one place is what stops them from drifting into slightly
different ideas of where a tag ends (C14 / F12): the attribute body accepts ``>``
inside a quoted value, because a naive ``[^>]*`` ends the tag at the first ``>`` of
``label="a > b"`` and leaks the rest into the answer.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

from palatium_ai.domain.policies.internal_vocabulary import VERBATIM_BLOCK_TYPES
from palatium_ai.domain.policies.payload_prune import DROP_KEY, prune_payload

if TYPE_CHECKING:
    from palatium_ai.domain.content import ContentDocument

#: Attribute body of one tag; quotes are honoured so ``>`` inside a value is data.
_HITL_ATTRS = r"""(?:[^>"']|"[^"]*"|'[^']*')*"""
HITL_ACTION_TAG_RE = re.compile(rf"<hitl-action\b(?P<attrs>{_HITL_ATTRS})/?>", re.IGNORECASE)
HITL_CHOICE_TAG_RE = re.compile(rf"<hitl-choice\b(?P<attrs>{_HITL_ATTRS})/?>", re.IGNORECASE)
_HITL_TAG_RE = re.compile(rf"</?hitl-(?:action|choice)\b{_HITL_ATTRS}/?>", re.IGNORECASE)
_HITL_OPENER_RE = re.compile(r"</?hitl-(?:action|choice)\b", re.IGNORECASE)
_MAX_HITL_TAIL = 512  # hitl-choice with a long options= JSON array
_HITL_TAG_OPENERS: tuple[str, ...] = ("<hitl-action", "<hitl-choice")
#: The shortest fragment that can only be the start of a tag. A bare ``<`` is not enough
#: (it is ordinary prose in ``a < b``), so "would print our grammar" starts here.
_HITL_MARKER_PREFIX = "<hitl"


def strip_hitl_markup(text: str) -> str:
    """Remove HITL protocol markup — notation, never content (V1).

    A complete tag becomes an ``actions[]`` entry in the parser and leaves the text, so
    no answer may carry one; a preview that painted it would show raw protocol syntax
    that disappears at ``result`` — the same guaranteed swap stripping internal
    vocabulary prevents (055).

    A tag that never closed — the stream was cut mid-attribute, or the model emitted
    ``<hitl-action`` without attributes — is also markup: it can never be parsed into
    an action, and printing it would show the user our grammar. Every surviving opener
    takes the rest of its line with it; a truncated tag has no content after it, and
    the following lines are the answer and stay.
    """
    cleaned = _HITL_TAG_RE.sub("", text)
    while (leftover := _HITL_OPENER_RE.search(cleaned)) is not None:
        line_end = cleaned.find("\n", leftover.start())
        cleaned = cleaned[: leftover.start()] + (cleaned[line_end:] if line_end >= 0 else "")
    return cleaned


def contains_hitl_markup(text: str) -> bool:
    """True when ``text`` would print a tag or a truncated tag.

    The cheap gate for callers that must *refuse* a value instead of rewriting it (a
    profile fact is stated as-is or not at all — rewriting a user's own value would
    misquote them). It answers the same question as ``strip_hitl_markup(text) != text``
    for every complete or truncated tag, and is the reason no second grammar exists.
    """
    return strip_hitl_markup(text) != text or _HITL_MARKER_PREFIX in text.casefold()


def hitl_markup_hold_cut(text: str) -> int:
    """How many characters of ``text`` may be painted now; an unfinished tag is held.

    The streaming preview paints append-only slices, so a tag cut by a chunk boundary
    would paint ``<hitl-a`` and the rest would arrive as garbage once the tag completes.
    Holding the fragment in the carry tail is the same treatment :func:`incomplete_hitl_tail`
    gives the markdown emitter; the caller emits ``text[:cut]`` and delivers the rest with
    the next slice.
    """
    tail = incomplete_hitl_tail(text)
    return len(text) - len(tail) if tail else len(text)


def incomplete_hitl_tail(text: str) -> str | None:
    """Hold a trailing truncated ``<hitl-action/>`` / ``<hitl-choice/>`` across chunks.

    A tag split across chunks parses as nothing (the parser needs the whole attribute
    list) and would paint its raw prefix in the preview, so the fragment stays in the
    carry tail until the next chunk joins it. A complete tag is not held: ``match``
    succeeds on the last opener, which is the only reliable test — "is there a ``>``
    after it" misreads a ``>`` inside a quoted label (C14).
    """
    lower = text.lower()
    # A bare prefix of an opener ("<hitl-a", "<hitl") cannot match the full pattern yet.
    for opener in _HITL_TAG_OPENERS:
        for size in range(1, len(opener)):
            if lower.endswith(opener[:size]):
                return text[-size:]
    last: re.Match[str] | None = None
    for last_found in _HITL_OPENER_RE.finditer(text):
        last = last_found
    if last is None:
        return None
    fragment = text[last.start() :]
    if len(fragment) > _MAX_HITL_TAIL:
        return None
    if _HITL_TAG_RE.match(fragment):
        return None
    return fragment


def strip_hitl_markup_fields(node: object) -> tuple[object, int]:
    """Scrub protocol markup from every text field of a dumped block payload.

    The schema-first contract carries ``actions[]`` as its own field, so no parser pass
    mints an action from text — and nothing removed a tag the model still wrote into a
    paragraph. The rule of :func:`strip_hitl_markup` is the same one the markdown parser
    applies, so it is applied here over the payload instead of being restated (055):

    * ``code``/``formula`` bodies are data, not prose — they keep their bytes (I11), the
      same exemption ``InternalVocabularyPolicy`` uses;
    * an entry that carried *only* the tag is dropped, never padded with whitespace
      (an empty text field fails the contract, and a blank block would fake content).

    Returns ``(payload, stripped_field_count)``; the payload is rebuilt only when
    something changed, so a clean document costs one walk and no copy.
    """
    if not _strip_field_values(node):
        return node, 0
    return prune_payload(node), 1


def strip_hitl_document_payload(payload: dict[str, object]) -> tuple[dict[str, object], int]:
    """Scrub protocol markup from the three user-visible fields of a dumped document.

    ``blocks`` and ``actions`` carry text and button captions; ``title`` is prose above
    the answer. They are the same fields the markdown parser, the deterministic builder
    and the schema parser already scrub — this helper is that walk, so a fourth call
    site cannot drift from the first three (050).

    ``meta`` is deliberately outside the walk: ``meta.citations[].quote`` is attachment
    text measured for I3, and rewriting it would eat evidence.

    The payload is edited in place and returned with the number of fields that changed;
    ``0`` means nothing was rebuilt and callers keep their original object.
    """
    stripped = 0
    blocks = payload.get("blocks")
    if isinstance(blocks, list):
        payload["blocks"], changed = strip_hitl_markup_fields(blocks)
        stripped += changed
    actions = payload.get("actions")
    if isinstance(actions, list):
        payload["actions"], changed = strip_hitl_markup_fields(actions)
        stripped += changed
    title = payload.get("title")
    if isinstance(title, str):
        clean = strip_hitl_markup(title)
        payload["title"] = clean
        stripped += int(clean != title)
    return payload, stripped


def clean_document(document: ContentDocument) -> tuple[ContentDocument, int]:
    """Strip protocol markup from a finished document's user-visible fields.

    The typed twin of :func:`strip_hitl_document_payload`, and the reason a document
    that never sees a parser can still be published safely: ``blocks``/``actions``/
    ``title`` lose the grammar, ``meta`` (measured citation quotes, I3) is left alone,
    and the model is rebuilt only when a field actually changed — a clean document costs
    one dump and keeps its identity, so callers can compare ``is`` and skip work.

    ``0`` means nothing changed. Every boundary that publishes a document to the user
    (the preview painter, the persisted turn, the ``result`` frame) calls this one
    function for the walk, so no fourth copy of the rule can drift (C14 / F12).
    """
    payload = document.model_dump(mode="json")
    payload, stripped = strip_hitl_document_payload(payload)
    if not stripped:
        return document, 0
    return type(document).model_validate(payload), stripped


def _strip_field_values(node: object) -> bool:
    """Walk a dumped payload in place; True when any string lost protocol markup."""
    if isinstance(node, dict):
        return _strip_mapping_fields(node)
    if isinstance(node, list):
        return _strip_sequence_fields(node)
    return False


def _strip_mapping_fields(node: dict[str, object]) -> bool:
    if node.get("type") in VERBATIM_BLOCK_TYPES:
        return False
    changed = False
    emptied = False
    for key, value in node.items():
        if isinstance(value, str):
            clean = strip_hitl_markup(value)
            if clean == value:
                continue
            node[key] = clean
            changed = True
            if value.strip() and not clean.strip():
                emptied = True
        elif isinstance(value, dict | list):
            changed = _strip_field_values(value) or changed
    if emptied:
        node[DROP_KEY] = True
    return changed


def _strip_sequence_fields(node: list[object]) -> bool:
    changed = False
    for index, value in enumerate(node):
        if isinstance(value, str):
            clean = strip_hitl_markup(value)
            if clean != value:
                node[index] = clean
                changed = True
        elif isinstance(value, dict | list):
            changed = _strip_field_values(value) or changed
    return changed


__all__ = [
    "HITL_ACTION_TAG_RE",
    "HITL_CHOICE_TAG_RE",
    "clean_document",
    "contains_hitl_markup",
    "hitl_markup_hold_cut",
    "incomplete_hitl_tail",
    "strip_hitl_document_payload",
    "strip_hitl_markup",
    "strip_hitl_markup_fields",
]
