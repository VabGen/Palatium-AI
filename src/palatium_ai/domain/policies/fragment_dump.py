# src/palatium_ai/domain/policies/fragment_dump.py

"""A fragment dump is never the published answer (P9 §6.1, owner rule 2026-12-10).

The defect this closes is structural, not stylistic: when the worker or the Formatter
returns a flat run of short rows — «• осуществляется партиями…», «• 120 000,00 BYN.» —
the person reads the *excerpts* the model collected and not an answer to the question.
The rule has one exemption the product already owns: a turn that asked for the file body
verbatim (``FileReferencePolicy.seals_thread_file_body``) *wants* fragments, so there the
dump is the deliverable.

Nothing here writes prose. Each repair reorganises the model's own strings:

1. label/value rows → ``KeyValueBlock`` (a metadata panel, no bullet chrome);
2. a lead line that opens a list with a colon → the section heading it already is;
3. the document's own title → a section heading in front of the run;
4. otherwise the rows are folded into one paragraph joined with ``;`` — every word the
   model wrote survives, the dump shape does not.

The policy is deterministic and idempotent: a repaired document is not a dump.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from palatium_ai.domain.content.content_document import ContentBlock, ContentDocument

#: Fewer rows than this still read as a list of points, not a catalogue dump.
MIN_ROWS = 4
#: A row this short cannot carry a whole point on its own — the dump signature.
SHORT_ROW_CHARS = 120

RepairKind = Literal["kv", "heading", "paragraph"]

_SEPARATOR = "; "
_MAX_JOINED_CHARS = 7_000


@dataclass(frozen=True, slots=True)
class FragmentDumpRepair:
    """The repaired document and how it was repaired (for the trace, not the answer)."""

    document: ContentDocument
    kind: RepairKind
    rows: int


class FragmentDumpPolicy:
    """Detect a bare fragment run and turn it into a document the model's words support."""

    @classmethod
    def apply(
        cls,
        document: ContentDocument,
        *,
        quote_requested: bool,
        list_requested: bool = False,
    ) -> FragmentDumpRepair | None:
        """Return the repair, or ``None`` when the document is already an answer.

        ``list_requested`` is the turn's own shape ask («преврати в список»): the rows are
        the artifact the person asked for, so they stay bullets and the repair supplies
        the section instead of melting them into a metadata panel.
        """
        if quote_requested:
            return None
        rows = cls.dump_rows(document)
        if rows < MIN_ROWS:
            return None
        titled = cls._promote_title_rows(document)
        if titled is not None:
            return FragmentDumpRepair(document=titled, kind="heading", rows=rows)
        if not list_requested:
            promoted = cls._promote_rows(document)
            if promoted is not None:
                return FragmentDumpRepair(document=promoted, kind="kv", rows=rows)
        headed = cls._lead_as_heading(document, require_colon=not list_requested) or cls._title_as_heading(document)
        if headed is not None:
            return FragmentDumpRepair(document=headed, kind="heading", rows=rows)
        if list_requested:
            # The person asked for this list: with no section to give it, the rows are the
            # artifact, so the answer stays as asked (never folded, never a panel).
            return None
        return FragmentDumpRepair(document=cls._fold_rows(document), kind="paragraph", rows=rows)

    # --- detection ---------------------------------------------------------

    @classmethod
    def dump_rows(cls, document: ContentDocument) -> int:
        """Row count of the flat dump, or ``0`` when the answer has any other shape.

        The predicate is the published contract, no stricter: a run of ``MIN_ROWS`` or
        more short rows is a dump when nothing else makes the answer a document — no
        section heading and no table. Rows count where the person reads them: list items
        *and* the model's own title lines that never became a ``HeadingBlock`` («1. Предмет
        договора»), because ``plain_text`` publishes both as bullet-shaped lines. A lead
        paragraph does *not* exempt the run: the person still reads «Как это работает:»
        as a section, and the repair turns that line into the heading it already is.
        """
        from palatium_ai.domain.content.content_document import (
            HeadingBlock,
            ListBlock,
            TableBlock,
        )

        if any(isinstance(block, (HeadingBlock, TableBlock)) for block in document.blocks):
            return 0
        items = tuple(item for block in document.blocks if isinstance(block, ListBlock) for item in block.items)
        if any(len(_item_body(item)) >= SHORT_ROW_CHARS for item in items):
            return 0
        titles = cls._title_row_count(document)
        # A catalogue the answer authored — documents, roles, instruction steps, a
        # requested requisites panel — is a list, not a dump: every row is a finished
        # named item, so there is no sentence the person is missing. Folding or
        # heading it would rewrite an answer that was already one (owner control 2a).
        if titles == 0 and (not items or all(_is_authored_item(item) for item in items)):
            return 0
        total = len(items) + titles
        return total if total >= MIN_ROWS else 0

    @classmethod
    def _title_row_count(cls, document: ContentDocument) -> int:
        """Rows the model wrote as their own paragraph («1. Предмет договора»).

        The same predicate ``promote_title_rows_to_headings`` acts on, so a document is
        never judged a dump by rows the repair would not touch.
        """
        from palatium_ai.domain.content.content_document import KeyValueBlock, ParagraphBlock
        from palatium_ai.domain.policies.mechanical_restructure import MechanicalRestructurePolicy

        blocks = document.blocks
        return sum(
            1
            for index, block in enumerate(blocks)
            if isinstance(block, ParagraphBlock)
            and index + 1 < len(blocks)
            and isinstance(blocks[index + 1], (ParagraphBlock, KeyValueBlock))
            and MechanicalRestructurePolicy.title_row_text(block) is not None
        )

    @classmethod
    def _promote_title_rows(cls, document: ContentDocument) -> ContentDocument | None:
        """Turn the model's own row-shaped section titles into real headings."""
        from palatium_ai.domain.policies.mechanical_restructure import MechanicalRestructurePolicy

        blocks = MechanicalRestructurePolicy.promote_title_rows_to_headings(document.blocks)
        if blocks is None:
            return None
        return document.model_copy(update={"blocks": blocks})

    # --- repairs -----------------------------------------------------------

    @classmethod
    def _promote_rows(cls, document: ContentDocument) -> ContentDocument | None:
        """Label/value rows become a metadata panel — the same table the Formatter uses."""
        from palatium_ai.domain.policies.mechanical_restructure import MechanicalRestructurePolicy

        blocks = MechanicalRestructurePolicy.promote_label_lists_to_kv(document.blocks)
        if blocks is None:
            return None
        return document.model_copy(update={"blocks": blocks})

    @classmethod
    def _lead_as_heading(cls, document: ContentDocument, *, require_colon: bool) -> ContentDocument | None:
        """The short line that opens the run is the section it heads.

        With ``require_colon`` only a label line is promoted («Как это работает:»). When
        the person asked for a list, the sentence that introduces it is the only heading
        available without writing one, so a short lead becomes the section
        (``_maybe_promote_heading`` in ``markdown_blocks`` ships the same rule).
        """
        from palatium_ai.domain.content.content_document import HeadingBlock, ListBlock, ParagraphBlock

        first_list = next(
            (index for index, block in enumerate(document.blocks) if isinstance(block, ListBlock)),
            None,
        )
        if first_list is None:
            return None
        lead = next(
            (index for index in range(first_list - 1, -1, -1) if isinstance(document.blocks[index], ParagraphBlock)),
            None,
        )
        if lead is None:
            return None
        text = str(getattr(document.blocks[lead], "text", "") or "").strip()
        limit = SHORT_ROW_CHARS if require_colon else 160
        if len(text) > limit:
            return None
        if require_colon and not text.endswith(":"):
            return None
        heading = HeadingBlock(level=2, text=text.rstrip(":"))
        return document.model_copy(update={"blocks": (*document.blocks[:lead], heading, *document.blocks[lead + 1 :])})

    @classmethod
    def _title_as_heading(cls, document: ContentDocument) -> ContentDocument | None:
        from palatium_ai.domain.content.content_document import HeadingBlock

        title = (document.title or "").strip()
        if not title:
            return None
        return document.model_copy(
            update={
                "title": None,
                "blocks": (HeadingBlock(level=2, text=title), *document.blocks),
            }
        )

    @classmethod
    def _fold_rows(cls, document: ContentDocument) -> ContentDocument:
        """Last resort: keep every row's words, drop the bullet chrome."""
        from palatium_ai.domain.content.content_document import ListBlock, ParagraphBlock

        kept: list[ContentBlock] = []
        for block in document.blocks:
            if not isinstance(block, ListBlock):
                kept.append(block)
                continue
            joined = _SEPARATOR.join(body for item in block.items if (body := _item_body(item)))
            if joined:
                kept.append(ParagraphBlock(type="paragraph", text=joined[:_MAX_JOINED_CHARS]))
        return document.model_copy(update={"blocks": tuple(kept)})


def _item_body(item: object) -> str:
    """A row's own words, label included — never a re-wording (I11)."""
    text = str(getattr(item, "text", "") or "").strip()
    emphasis = str(getattr(item, "emphasis", "") or "").strip()
    return f"{emphasis}: {text}" if emphasis and text else (emphasis or text)


def _is_authored_item(item: object) -> bool:
    """True when the row is a finished named item, not a fragment of a sentence.

    The dump signature is an excerpt: lowercase mid-sentence («осуществляется партиями…»),
    a bare number, a date («до 31 декабря 2026 года»). A catalogue row starts with a name
    — «Договор поставки ДП-12/2026…», «Поставщик — ООО «Гамма»…», «Откройте карточку…» —
    and reads as an item on its own. Shape only; no vocabulary list, no length guard
    beyond the row cap the detector already applies.
    """
    body = _item_body(item).strip()
    if not body or len(body.split()) < 2:
        return False
    if str(getattr(item, "emphasis", "") or "").strip():
        # A label/value row is a metadata panel row (the product's own KV shape), not a
        # catalogue item: it is exactly what ``promote_label_lists_to_kv`` renders.
        return False
    return body[0].isupper()


__all__ = ["MIN_ROWS", "SHORT_ROW_CHARS", "FragmentDumpPolicy", "FragmentDumpRepair"]
