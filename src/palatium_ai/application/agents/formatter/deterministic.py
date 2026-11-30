# src/palatium_ai/application/agents/formatter/deterministic.py

"""Deterministic ContentDocument emit from ready source (emergency / hop soft-degrade).

Presentation (icons, sections, brand) belongs to the Formatter LLM path.
This module only blockifies cleaned prose when budget forbids an LLM call.
"""

from __future__ import annotations

from typing import Literal

from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
from palatium_ai.application.agents.formatter.config import (
    FORMATTER_FAST_PATH_CONFIDENCE,
    FORMATTER_SOURCE_MAX_CHARS,
)
from palatium_ai.application.agents.formatter.icon_sanitizer import strip_hitl_markup
from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta, seals_verbatim_body
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.content.content_document import DocumentMeta
from palatium_ai.domain.content.markdown_blocks import prose_to_blocks
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy

EmitMode = Literal["deterministic_blockify", "passthrough_paragraph"]

# Re-export for callers that imported cleanup from this module.
__all__ = [
    "aligned_document_from_source",
    "document_from_source_content",
    "mechanical_cleanup",
]


def document_from_source_content(
    source: str,
    *,
    task_input: FormatterInput,
    confidence: float = FORMATTER_FAST_PATH_CONFIDENCE,
) -> ContentDocument:
    """Emit a ContentDocument from ready source text (no LLM).

    Blockified by the same GFM parser the Formatter response uses (``gfm_source_blocks``):
    a draft that already carries a table, a callout or a numbered checklist must reach the
    user as those blocks, not as prose with raw pipes (live defect 2026-11-23). Only the
    paragraph cap differs — this path splits long drafts at ``FORMATTER_SOURCE_MAX_CHARS``.
    """
    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or "und"
    # Single choke point for every deterministic emit (fallback, fast path): an
    # envelope is a machine wrapper, never answer prose (ADR 0025 / V3).
    #
    # A sealed extraction (OCR / «дай текст») is the answer verbatim: cleanup must not
    # append a fence or collapse a blank run there (I11). The decision comes from the
    # same policy adapter ``fast_path`` uses, never from a local capability guess.
    verbatim = seals_verbatim_body(task_input)
    # Two boundaries, one rule (S4): the parser strips ``<hitl-*>`` and mints ``actions[]``
    # from it, so the notation is never answer text. ``gfm_source_blocks`` is the GFM
    # parser without that pass, therefore this choke point — the only builder for the
    # fallback and the fast path — drops the tag itself. Applies to a sealed body too: a
    # file that could mint a tag would be a worse leak than a removed protocol token, and
    # the LLM path already strips it there (``_extract_hitl`` before blockifying).
    cleaned = mechanical_cleanup(
        strip_hitl_markup(UntrustedEnvelopePolicy.unwrap(source)),
        verbatim=verbatim,
    )
    # Verbatim keeps its edges too — a trailing newline belongs to the file. Only the
    # non-verbatim path trims the transport padding around the answer.
    text = cleaned if verbatim else cleaned.strip()
    if text.strip():
        title, blocks = gfm_source_blocks(text, max_paragraph_chars=FORMATTER_SOURCE_MAX_CHARS)
        if not blocks:
            # A source with no line the parser recognises still owes one block: the domain
            # helper is the same builder used for a prose chunk, so the fallback invents nothing.
            title, blocks = prose_to_blocks(text, max_paragraph_chars=FORMATTER_SOURCE_MAX_CHARS)
    else:
        # An empty sealed file (OCR read zero bytes, extract of a blank page) owes the user
        # *nothing* — a paragraph holding one space is an invented block that renders as an
        # empty bubble and, in verbatim mode, pretends the file had content (I11). Emptiness
        # is left visible; the caller decides whether an empty document is an honest exit.
        title, blocks = None, ()
    return ContentDocument(
        schema_version=1,
        locale=locale,
        title=title,
        blocks=blocks,
        actions=(),
        meta=DocumentMeta(
            confidence=confidence,
            requires_review=task_input.requires_review,
            source_refs=(),
            interaction="none",
        ),
    )


def aligned_document_from_source(
    source: str,
    *,
    task_input: FormatterInput,
    confidence: float = FORMATTER_FAST_PATH_CONFIDENCE,
) -> tuple[ContentDocument, EmitMode]:
    """Build + meta-align document; report whether structure beyond paragraphs was used."""
    document = align_formatter_meta(
        document_from_source_content(source, task_input=task_input, confidence=confidence),
        task_input,
    )
    mode: EmitMode = (
        "passthrough_paragraph"
        if all(block.type == "paragraph" for block in document.blocks) and document.title is None
        else "deterministic_blockify"
    )
    return document, mode
