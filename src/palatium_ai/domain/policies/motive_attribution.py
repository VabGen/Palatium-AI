# src/palatium_ai/domain/policies/motive_attribution.py

"""Remove a fabricated motive from the answer before the user reads it (C6).

The audit found that neither the prompts nor any output guard stopped the Formatter
from explaining its own behaviour with a feeling or an intention it never had:

    «Я просто не хочу быть навязчивым, поэтому…»
    «Я решил не уточнять, потому что…»

That is not a style problem: the sentence asserts an internal state the product does
not have, and the user has no way to tell it from a real fact about the turn. A prompt
request is not a guardrail (020), so the fix is a deterministic post-process on the
last user-facing boundary (``align_formatter_meta``) — the same place the false
«current session» frame and internal vocabulary are already removed.

Scope is deliberately narrow, and each border is a decision:

* only a **closed set of self-attributed motive markers** (our own speech acts, never
  a list of user phrases, 055);
* only a **sentence** is removed, never the fact next to it — the answer keeps every
  measured claim (I10: edit, do not silently log);
* a **quoted** sentence is left alone: «…» / "…" is someone else's words, and the
  assistant may be quoting the user;
* an emptied block is dropped instead of being painted blank (the document contract
  allows an empty answer, not a whitespace paragraph).
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    ContentDocument,
    ListBlock,
    ListItem,
    ParagraphBlock,
    StepItem,
    StepsBlock,
)

#: One sentence with its terminator; a newline is always a boundary. Bare fragments
#: (a bullet without punctuation) still match, so a list row is one unit.
_SENTENCE_RE = re.compile(r"[^.!?…\n]+[.!?…]*")
#: Quoted speech belongs to someone else; a motive inside quotes is not our claim.
_QUOTED_RE = re.compile(r"[«»\"“”„]")

#: Self-attributed motive / feeling / deliberate intent — first person + a marker.
#: Not a user-ask classifier: every pattern names **our** statement about ourselves.
_MOTIVE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE | re.UNICODE)
    for pattern in (
        r"\bя\s+(?:просто\s+)?не\s+хотел[аи]?\b",
        r"\bмне\s+(?:просто\s+)?не\s+хотелось\b",
        r"\bя\s+(?:просто\s+)?не\s+хочу\s+быть\b",
        r"\bя\s+(?:это\s+)?(?:намеренно|специально|умышленно)\b",
        r"\bя\s+(?:просто\s+)?реш(?:ил|ила)\s+(?:не|промолчать|сказать|уточнить|оставить|быть)\b",
        r"\bмне\s+показалось\b",
        r"\bя\s+(?:просто\s+)?посчитал[аи]?\s+(?:нужным|лучше|правильным|уместным)\b",
        r"\bi\s+(?:just\s+)?(?:did\s+not|didn't)\s+(?:want|mean)\s+to\b",
        r"\bi\s+(?:just\s+)?(?:didn't|did\s+not)\s+want\s+to\s+be\b",
        r"\bi\s+(?:deliberately|intentionally|purposely)\b",
        r"\bi\s+(?:just\s+)?decided\s+(?:not\s+to|to\s+stay\s+quiet|to\s+ask|to\s+clarify)\b",
        r"\bit\s+seemed\s+to\s+me\b",
    )
)


@dataclass(frozen=True, slots=True)
class MotiveEdit:
    """The edited document plus what the edit did — measured, not assumed."""

    document: ContentDocument
    stripped_sentences: int = 0
    emptied_blocks: int = 0
    changed_blocks: tuple[int, ...] = field(default_factory=tuple)

    @property
    def changed(self) -> bool:
        return self.stripped_sentences > 0


class MotiveAttributionPolicy:
    """Pure, deterministic removal of a self-attributed motive sentence."""

    @classmethod
    def has_motive(cls, text: str) -> bool:
        """True when one unquoted sentence claims an intent/feeling of ours."""
        return any(cls._is_motive_sentence(sentence) for sentence in _SENTENCE_RE.findall(text))

    @classmethod
    def strip_text(cls, text: str) -> tuple[str, int]:
        """Drop motive sentences from ``text``; return the remainder and the count."""
        kept: list[str] = []
        stripped = 0
        for sentence in _SENTENCE_RE.findall(text):
            if cls._is_motive_sentence(sentence):
                stripped += 1
                continue
            kept.append(sentence)
        if stripped == 0:
            return text, 0
        remainder = " ".join("".join(kept).split())
        return remainder, stripped

    @classmethod
    def strip(cls, document: ContentDocument) -> MotiveEdit:
        """Rewrite every prose block that carries a fabricated motive."""
        blocks: list[object] = []
        stripped_sentences = 0
        emptied_blocks = 0
        changed_blocks: list[int] = []
        for index, block in enumerate(document.blocks):
            replacement, removed, emptied = cls._strip_block(block)
            if removed:
                stripped_sentences += removed
                changed_blocks.append(index)
                if emptied:
                    emptied_blocks += 1
                if replacement is None:
                    continue
                blocks.append(replacement)
                continue
            blocks.append(block)
        if stripped_sentences == 0:
            return MotiveEdit(document=document)
        return MotiveEdit(
            document=document.model_copy(update={"blocks": tuple(blocks)}),
            stripped_sentences=stripped_sentences,
            emptied_blocks=emptied_blocks,
            changed_blocks=tuple(changed_blocks),
        )

    @classmethod
    def _is_motive_sentence(cls, sentence: str) -> bool:
        if not sentence.strip() or _QUOTED_RE.search(sentence):
            return False
        return any(pattern.search(sentence) for pattern in _MOTIVE_PATTERNS)

    @classmethod
    def _strip_block(cls, block: object) -> tuple[object | None, int, bool]:
        """Return (replacement or None to drop, removed sentences, emptied flag)."""
        if isinstance(block, ParagraphBlock):
            return cls._strip_paragraph(block)
        if isinstance(block, CalloutBlock):
            return cls._strip_callout(block)
        if isinstance(block, ListBlock):
            return cls._strip_list(block)
        if isinstance(block, StepsBlock):
            return cls._strip_steps(block)
        return block, 0, False

    @classmethod
    def _strip_paragraph(cls, block: ParagraphBlock) -> tuple[object | None, int, bool]:
        text, removed = cls.strip_text(block.text)
        if removed == 0:
            return block, 0, False
        if not text:
            return None, removed, True
        return block.model_copy(update={"text": text}), removed, False

    @classmethod
    def _strip_callout(cls, block: CalloutBlock) -> tuple[object | None, int, bool]:
        body, body_removed = cls.strip_text(block.body)
        title_clean, title_removed = cls.strip_text(block.title or "")
        removed = body_removed + title_removed
        if removed == 0:
            return block, 0, False
        if not body:
            return None, removed, True
        update: dict[str, object] = {"body": body}
        if title_removed:
            update["title"] = title_clean or None
        return block.model_copy(update=update), removed, False

    @classmethod
    def _strip_list(cls, block: ListBlock) -> tuple[object | None, int, bool]:
        items: list[ListItem] = []
        removed = 0
        for item in block.items:
            text, item_removed = cls.strip_text(item.text)
            removed += item_removed
            if item_removed and not text:
                continue
            items.append(item if item_removed == 0 else item.model_copy(update={"text": text}))
        if removed == 0:
            return block, 0, False
        if not items:
            return None, removed, True
        return block.model_copy(update={"items": tuple(items)}), removed, False

    @classmethod
    def _strip_steps(cls, block: StepsBlock) -> tuple[object | None, int, bool]:
        steps: list[StepItem] = []
        removed = 0
        for step in block.items:
            title_clean, title_removed = cls.strip_text(step.title)
            body_clean, body_removed = cls.strip_text(step.body)
            removed += title_removed + body_removed
            if title_removed + body_removed == 0:
                steps.append(step)
                continue
            if not title_clean or not body_clean:
                continue
            steps.append(step.model_copy(update={"title": title_clean, "body": body_clean}))
        if removed == 0:
            return block, 0, False
        if not steps:
            return None, removed, True
        return block.model_copy(update={"items": tuple(steps)}), removed, False


__all__ = ["MotiveAttributionPolicy", "MotiveEdit"]
