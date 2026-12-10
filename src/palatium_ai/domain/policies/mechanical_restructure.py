# src/palatium_ai/domain/policies/mechanical_restructure.py

"""0-LLM reshape of a persisted ``ContentDocument`` (response-shapes wave 3).

When the user asks to restructure / apply an explicit ``response_shape`` and the prior
answer already holds typed blocks, inventing new facts via Formatter LLM is wasteful
and risks layout thrash. This policy only rearranges existing blocks — never invents
cell values, step titles or section prose (055). If the target shape cannot be met
from the prior blocks alone, return ``None`` and let Formatter call the LLM.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Final

from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    CodeBlock,
    ContentBlock,
    ContentDocument,
    DocumentKind,
    FormulaBlock,
    HeadingBlock,
    KeyValueBlock,
    KeyValueItem,
    ListBlock,
    ListItem,
    ParagraphBlock,
    StepItem,
    StepsBlock,
    TableBlock,
)
from palatium_ai.domain.policies.shape import ShapeRecipePolicy
from palatium_ai.domain.policies.transform import TransformPolicy
from palatium_ai.domain.policies.types import (
    ResponseShape,
    TransformationKind,
)

_KV_SEP: Final[tuple[str, ...]] = (":", "—", "–", "-")


@dataclass(frozen=True, slots=True)
class MechanicalRestructureDecision:
    """Outcome of one mechanical attempt — ``document is None`` means call the LLM."""

    document: ContentDocument | None
    reason: str


class MechanicalRestructurePolicy:
    """Pure policy: reuse / reshape prior blocks without an LLM."""

    @classmethod
    def apply(
        cls,
        prior: ContentDocument | None,
        *,
        shape: ResponseShape | str,
        transformation: TransformationKind | str | None,
        task_kind: str | None = None,
    ) -> MechanicalRestructureDecision:
        if prior is None or not prior.blocks:
            return MechanicalRestructureDecision(None, "no_prior_document")
        if TransformPolicy.needs_reason_over_prior(transformation):
            return MechanicalRestructureDecision(None, "content_transform_needs_llm")

        kind = ShapeRecipePolicy.coerce(shape)
        recipe = ShapeRecipePolicy.resolve(shape=kind, task_kind=task_kind or "knowledge_request")

        if kind == "prose":
            return MechanicalRestructureDecision(
                cls._with_blocks(prior, cls._flatten_to_paragraphs(prior.blocks)),
                "flatten_to_prose",
            )

        if recipe is not None:
            if ShapeRecipePolicy.validate(prior, recipe).satisfied:
                return MechanicalRestructureDecision(prior, "prior_already_satisfies_shape")
            promoted = cls._try_promote(prior, kind)
            if promoted is not None and ShapeRecipePolicy.validate(promoted, recipe).satisfied:
                return MechanicalRestructureDecision(promoted, f"promoted_to_{kind}")
            return MechanicalRestructureDecision(None, "shape_needs_llm")

        # ``auto`` + layout-only restructure: keep substance, let align fill icons/locale.
        if TransformPolicy.coerce(transformation) == "restructure":
            return MechanicalRestructureDecision(prior, "restructure_reuse_prior")
        return MechanicalRestructureDecision(None, "not_eligible")

    @classmethod
    def _try_promote(cls, prior: ContentDocument, shape: ResponseShape) -> ContentDocument | None:
        if shape == "plan":
            steps = cls.promote_emphasized_ordered_lists(prior.blocks)
            if steps is None:
                return None
            return cls._with_blocks(prior, steps)
        if shape == "document_analysis":
            promoted = cls.promote_label_lists_to_kv(prior.blocks)
            return cls._with_blocks(prior, promoted) if promoted is not None else None
        if shape == "inventory":
            promoted = cls.promote_parallel_paragraphs_to_list(prior.blocks)
            return cls._with_blocks(prior, promoted) if promoted is not None else None
        if shape == "comparison_table":
            return None
        return None

    @classmethod
    def promote_emphasized_ordered_lists(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...] | None:
        """Public entry for align/formatter paths — same rules as plan promote."""
        return cls._lists_to_steps(blocks)

    @classmethod
    def inventories_use_list_markers(
        cls,
        *,
        shape: ResponseShape | str,
        kind: DocumentKind | str | None,
    ) -> bool:
        """Analysis inventories render as bullets/checks, not step number badges.

        ``plan`` keeps StepsBlock chrome. ``inventory`` / ``document_analysis``
        (and ``auto`` + ``meta.kind=analysis``) treat status-less titled rows as
        catalogues — shape/kind axis, not phrase lists (055).
        """
        coerced = ShapeRecipePolicy.coerce(shape)
        if coerced == "plan":
            return False
        if coerced in {"inventory", "document_analysis"}:
            return True
        return coerced == "auto" and kind == "analysis"

    @classmethod
    def promote_parallel_paragraphs_to_list(
        cls,
        blocks: tuple[ContentBlock, ...],
    ) -> tuple[ContentBlock, ...] | None:
        """Catalogue-shaped blocks → one unordered ListBlock (W10 p1_list).

        Accepts ≥2 consecutive paragraphs **or** a KeyValue panel (Formatter
        often emits ``kv`` for «N преимуществ»). Leading heading/callout kept.
        Already-valid unordered lists are left alone.
        """
        if any(isinstance(b, ListBlock) and b.style != "ordered" and len(b.items) >= 2 for b in blocks):
            return None
        out: list[ContentBlock] = []
        pending: list[ParagraphBlock] = []
        converted = False

        def _flush() -> None:
            nonlocal converted
            if len(pending) < 2:
                out.extend(pending)
                pending.clear()
                return
            items = tuple(ListItem(text=p.text.strip()[:2000] or " ", emphasis=None, icon=None) for p in pending)
            out.append(ListBlock(type="list", style="unordered", items=items))
            pending.clear()
            converted = True

        for block in blocks:
            if isinstance(block, KeyValueBlock) and len(block.items) >= 2:
                _flush()
                items = tuple(
                    ListItem(
                        text=(row.value.strip()[:2000] or " "),
                        emphasis=(row.label.strip()[:200] or None),
                        icon=None,
                    )
                    for row in block.items
                )
                out.append(ListBlock(type="list", style="unordered", items=items))
                converted = True
                continue
            if isinstance(block, ParagraphBlock) and block.text.strip():
                pending.append(block)
                continue
            _flush()
            out.append(block)
        _flush()
        return tuple(out) if converted else None

    @classmethod
    def demote_inventory_steps(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...] | None:
        """Status-less Steps → unordered ListBlock (plain bullets).

        Progress ``status`` on any item keeps the StepsBlock (real timeline).
        Row icons are not stamped — heading/callout chrome is enough (Big Tech
        laconic; density prune lives in ``PresentationIconPolicy``).
        """
        out: list[ContentBlock] = []
        converted = False
        for block in blocks:
            if not isinstance(block, StepsBlock) or len(block.items) < 1 or any(item.status is not None for item in block.items):
                out.append(block)
                continue
            items = tuple(
                ListItem(
                    text=(item.body or " ").strip()[:2000] or " ",
                    emphasis=item.title.strip()[:200] or None,
                    icon=None,
                )
                for item in block.items
            )
            out.append(ListBlock(type="list", style="unordered", items=items))
            converted = True
        return tuple(out) if converted else None

    @classmethod
    def promote_label_lists_to_kv(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...] | None:
        """Unordered list of ``emphasis``/``Label: value`` rows → ``KeyValueBlock``.

        Only when every item is a clear label/value pair (≥2 items). Nested rows
        (``level > 0``) stay lists — they are hierarchy, not metadata panels.
        """
        out: list[ContentBlock] = []
        converted = False
        for block in blocks:
            if (
                not isinstance(block, ListBlock)
                or block.style != "unordered"
                or len(block.items) < 2
                or any(item.level > 0 for item in block.items)
                # Checklist / token markers stay lists — kv would drop dots/checks.
                or any(item.icon is not None for item in block.items)
            ):
                out.append(block)
                continue
            items = tuple(kv for item in block.items if (kv := cls._list_item_as_kv(item)) is not None)
            if len(items) < 2 or len(items) != len(block.items):
                out.append(block)
                continue
            out.append(KeyValueBlock(type="kv", items=items))
            converted = True
        return tuple(out) if converted else None

    @classmethod
    def promote_title_rows_to_headings(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...] | None:
        """Section titles the model wrote as rows → ``HeadingBlock``.

        The model often writes a numbered or bulleted section title as its own line
        («1. Предмет договора», «**2. Правовое последствие**») with the body in the
        following blocks. The parser keeps that line a paragraph, so the published
        answer reads as a flat fragment run — the transcript claimed a structure the
        document does not have. Only a short one-line row *that a body follows* is a
        title: a trailing bullet row stays the list row it is. No words are added.
        """
        out: list[ContentBlock] = []
        converted = False
        for index, block in enumerate(blocks):
            nxt = blocks[index + 1] if index + 1 < len(blocks) else None
            title = cls.title_row_text(block) if isinstance(nxt, (ParagraphBlock, KeyValueBlock)) else None
            if title is None:
                out.append(block)
                continue
            out.append(HeadingBlock(type="heading", level=2, text=title))
            converted = True
        return tuple(out) if converted else None

    @staticmethod
    def title_row_text(block: ContentBlock) -> str | None:
        """The title carried by a short one-line row, or ``None`` when it is body text."""
        if not isinstance(block, ParagraphBlock):
            return None
        text = (block.text or "").strip()
        if not text or "\n" in text or len(text) >= 120:
            return None
        emphasized = re.fullmatch(r"\*\*(?P<body>[^*\n]+)\*\*", text)
        if emphasized is not None:
            text = emphasized.group("body").strip()
        row = re.match(r"^(?:\d+[.)]|[-*•])\s+(?P<body>\S.*)$", text)
        if row is not None:
            return row.group("body").strip()
        return text if emphasized is not None else None

    @classmethod
    def _list_item_as_kv(cls, item: ListItem) -> KeyValueItem | None:
        label = (item.emphasis or "").strip()
        value = (item.text or "").strip()
        if label and value:
            return KeyValueItem(label=label[:200], value=value[:2000])
        for sep in _KV_SEP:
            if sep not in item.text:
                continue
            left, _, right = item.text.partition(sep)
            left, right = left.strip(), right.strip()
            if left and right and len(left) <= 200:
                return KeyValueItem(label=left[:200], value=right[:2000])
        return None

    @classmethod
    def _lists_to_steps(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...] | None:
        """Ordered list with bold emphasis (or ``Title: body`` text) → one StepsBlock."""
        out: list[ContentBlock] = []
        converted = False
        for block in blocks:
            if not isinstance(block, ListBlock) or block.style != "ordered" or len(block.items) < 2:
                out.append(block)
                continue
            items = tuple(step for item in block.items if (step := cls._list_item_as_step(item)) is not None)
            if len(items) < 2:
                out.append(block)
                continue
            out.append(StepsBlock(type="steps", items=items))
            converted = True
        return tuple(out) if converted else None

    @classmethod
    def _list_item_as_step(cls, item: ListItem) -> StepItem | None:
        emphasis = (item.emphasis or "").strip()
        if emphasis:
            return StepItem(title=emphasis[:200], body=(item.text or " ")[:2000])
        for sep in _KV_SEP:
            if sep in item.text:
                title, _, body = item.text.partition(sep)
                title, body = title.strip(), body.strip()
                if title and body:
                    return StepItem(title=title[:200], body=body[:2000])
        return None

    @classmethod
    def _flatten_to_paragraphs(cls, blocks: tuple[ContentBlock, ...]) -> tuple[ContentBlock, ...]:
        paragraphs: list[ParagraphBlock] = []
        for block in blocks:
            for line in _block_lines(block):
                text = line.strip()
                if text:
                    paragraphs.append(ParagraphBlock(text=text[:8000]))
        return tuple(paragraphs) or (ParagraphBlock(text=" "),)

    @classmethod
    def _with_blocks(cls, prior: ContentDocument, blocks: tuple[ContentBlock, ...]) -> ContentDocument:
        _ = cls
        return prior.model_copy(update={"blocks": blocks, "actions": (), "meta": prior.meta})


def _block_lines(block: ContentBlock) -> list[str]:
    match block:
        case HeadingBlock(text=text) | ParagraphBlock(text=text):
            return [text]
        case CalloutBlock(title=title, body=body):
            return [*([title] if title else []), body]
        case CodeBlock(content=content) | FormulaBlock(latex=content):
            return [content]
        case ListBlock(items=items):
            return [f"{item.emphasis}: {item.text}" if item.emphasis else item.text for item in items]
        case StepsBlock(items=items):
            return [f"{item.title}: {item.body}" for item in items]
        case KeyValueBlock(items=items):
            return [f"{item.label}: {item.value}" for item in items]
        case TableBlock(columns=columns, rows=rows):
            return [" | ".join(columns), *(" | ".join(row) for row in rows)]
        case _:
            return []


__all__ = ["MechanicalRestructureDecision", "MechanicalRestructurePolicy"]
