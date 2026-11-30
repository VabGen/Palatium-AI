# src/palatium_ai/domain/policies/section_labels.py

"""Recover sections the Formatter authored *inside* one paragraph (055).

A dense answer is sometimes forced into a single ``paragraph``: ``comparison_table``
allows one takeaway paragraph after the table, and the model needs a home for both the
verdict and the recommendation. It then writes them as bold labelled leads in one
string:

    **Итоговый вывод:** … **Рекомендация:** …

That is not emphasis — a bold label followed by a colon at a sentence start is a typed
section marker, so the paragraph is really a section sequence rendered as one wall of
text. This policy restores the authored structure: every lead becomes a ``heading`` and
its text a ``paragraph``.

No invention: the heading text is the model's own label copied verbatim, only the
``**``/``:`` decoration is dropped, and the bodies are the original sentences. Labels
are never matched by wording (055) — the trigger is markdown shape plus sentence
position, and at least two leads per paragraph, because one bold lead is ordinary
emphasis (``**Важно:** …``).
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Final

from palatium_ai.domain.content.content_document import (
    ContentBlock,
    ContentDocument,
    HeadingBlock,
    ParagraphBlock,
)

#: ``**Label:**`` / ``**Label**:`` — the colon may live inside or after the bold run.
_BOLD_LABEL_RE: Final = re.compile(r"\*\*(?P<label>[^*\n]{1,80}?)(?P<inner>:?)\*\*(?P<outer>:?)\s*")
#: A section label is a noun phrase, not a sentence: longer runs are prose emphasis.
_MAX_LABEL_WORDS: Final = 8
#: One lead is emphasis, two leads are a section sequence.
_MIN_LEADS: Final = 2
#: Characters that make the bold run a sentence fragment instead of a label.
_NOT_A_LABEL: Final = frozenset(".!?…:;*|")
_SENTENCE_END: Final = frozenset(".!?…")


@dataclass(frozen=True, slots=True)
class _Lead:
    """One authored label inside a paragraph, with where its body begins."""

    label: str
    start: int
    body_at: int


def _leads(text: str) -> list[_Lead]:
    """Labelled leads at sentence starts, in order (empty when there are none)."""
    found: list[_Lead] = []
    for match in _BOLD_LABEL_RE.finditer(text):
        if not (match.group("inner") or match.group("outer")):
            continue
        label = match.group("label").strip()
        if not label or len(label.split()) > _MAX_LABEL_WORDS:
            continue
        if any(char in _NOT_A_LABEL for char in label):
            continue
        if not _at_sentence_start(text, match.start()):
            continue
        if match.end() >= len(text):
            # A trailing label with no body is a caption, not a section.
            continue
        found.append(_Lead(label=label, start=match.start(), body_at=match.end()))
    return found


def _at_sentence_start(text: str, at: int) -> bool:
    prefix = text[:at].rstrip()
    return not prefix or prefix[-1] in _SENTENCE_END


class SectionLabelsPolicy:
    """Pure: one paragraph with ≥2 authored leads → headings + bodies, nothing else."""

    @classmethod
    def has_fused_sections(cls, text: str) -> bool:
        """True when the paragraph carries a section sequence instead of prose."""
        return len(_leads(text)) >= _MIN_LEADS

    @classmethod
    def split(cls, block: ContentBlock) -> tuple[ContentBlock, ...]:
        """Section sequence for a fused paragraph; ``(block,)`` when it is plain prose."""
        if not isinstance(block, ParagraphBlock) or "**" not in block.text:
            return (block,)
        leads = _leads(block.text)
        if len(leads) < _MIN_LEADS:
            return (block,)
        blocks: list[ContentBlock] = []
        prefix = block.text[: leads[0].start].strip()
        if prefix:
            blocks.append(ParagraphBlock(text=prefix))
        for position, lead in enumerate(leads):
            stop = leads[position + 1].start if position + 1 < len(leads) else len(block.text)
            body = block.text[lead.body_at : stop].strip()
            if not body:
                # A lead with an empty body means the text was not a section sequence.
                return (block,)
            blocks.append(HeadingBlock(level=2, text=lead.label))
            blocks.append(ParagraphBlock(text=body))
        return tuple(blocks)

    @classmethod
    def apply(cls, document: ContentDocument) -> ContentDocument:
        """Split every fused paragraph; returns the same document when there is none."""
        out: list[ContentBlock] = []
        changed = False
        for block in document.blocks:
            split = cls.split(block)
            if len(split) != 1 or split[0] is not block:
                changed = True
            out.extend(split)
        if not changed:
            return document
        return document.model_copy(update={"blocks": tuple(out)})


__all__ = ["SectionLabelsPolicy"]
