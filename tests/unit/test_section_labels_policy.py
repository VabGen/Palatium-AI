# tests/unit/test_section_labels_policy.py

"""Authored section labels inside one paragraph → headings, not a wall of text (055).

Live defect (2026-11-20): a `comparison_table` answer closed with one 814-char paragraph
``**Итоговый вывод:** … **Рекомендация:** …`` — the verdict and the recommendation are
two semantic sections rendered as one block, so the user reads a solid text.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.section_labels import SectionLabelsPolicy

_VERDICT_BODY = (
    "Скан 1 значительно более защищён для Заказчика: эскроу-агент, замена устаревающих "
    "компонентов и бремя доказывания на Исполнителе."
)
_RECOMMENDATION_BODY = (
    "ориентироваться на **Скан 1**, он юридически значимый (подписанный) и содержит "
    "дополнительные гарантии, отсутствующие в черновике."
)
_FUSED = f"**Итоговый вывод:** {_VERDICT_BODY} **Рекомендация:** {_RECOMMENDATION_BODY}"


def _document(*blocks: object, kind: str = "analysis") -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=tuple(blocks),  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.9, kind=kind),  # type: ignore[arg-type]
    )


def _formatter_input() -> FormatterInput:
    return FormatterInput(
        task_id="t1",
        context_packet=ContextPacket(
            task_id="t1",
            user_text="сравни два скана",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="analyze",
            requires_mcp=False,
            candidate_capabilities=(),
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="comparison",
            ),
            context_summary="doc",
            response_shape="comparison_table",
        ),
        worker_summary="x",
        response_locale="ru-RU",
    )


def test_fused_takeaway_and_recommendation_become_two_sections() -> None:
    blocks = SectionLabelsPolicy.split(ParagraphBlock(text=_FUSED))

    assert [block.type for block in blocks] == ["heading", "paragraph", "heading", "paragraph"]
    headings = [block.text for block in blocks if isinstance(block, HeadingBlock)]
    bodies = [block.text for block in blocks if isinstance(block, ParagraphBlock)]
    assert headings == ["Итоговый вывод", "Рекомендация"]
    # Nothing is invented: the bodies are the authored sentences, label decoration dropped.
    assert bodies == [_VERDICT_BODY, _RECOMMENDATION_BODY]


def test_one_bold_lead_is_emphasis_and_stays_a_paragraph() -> None:
    paragraph = ParagraphBlock(text="**Важно:** согласовать редакцию до пятницы.")

    assert SectionLabelsPolicy.split(paragraph) == (paragraph,)


def test_bold_without_a_colon_is_not_a_section_label() -> None:
    paragraph = ParagraphBlock(text="**Скан 1** подписан. **Скан 2** остался черновиком.")

    assert SectionLabelsPolicy.split(paragraph) == (paragraph,)


def test_label_must_start_a_sentence() -> None:
    paragraph = ParagraphBlock(text="Заказчик выбирает **Скан 1:** он подписан; **Скан 2:** черновик остаётся в работе.")

    assert SectionLabelsPolicy.split(paragraph) == (paragraph,)


def test_text_before_the_first_label_is_kept_as_a_leading_paragraph() -> None:
    blocks = SectionLabelsPolicy.split(ParagraphBlock(text=f"Сравнение готово. {_FUSED}"))

    assert [block.type for block in blocks] == [
        "paragraph",
        "heading",
        "paragraph",
        "heading",
        "paragraph",
    ]
    assert blocks[0].text == "Сравнение готово."  # type: ignore[union-attr]


def test_split_is_idempotent() -> None:
    once = SectionLabelsPolicy.split(ParagraphBlock(text=_FUSED))
    twice = tuple(block for item in once for block in SectionLabelsPolicy.split(item))

    assert twice == once


def test_paragraph_without_labels_is_returned_untouched() -> None:
    paragraph = ParagraphBlock(text="Скан 1 подписан, Скан 2 — черновик.")
    split = SectionLabelsPolicy.split(paragraph)

    assert len(split) == 1
    assert split[0] is paragraph


def test_non_paragraph_blocks_are_never_split() -> None:
    heading = HeadingBlock(text="**Итоговый вывод:** Скан 1")

    assert SectionLabelsPolicy.split(heading) == (heading,)


def test_apply_keeps_block_order_and_returns_same_document_when_clean() -> None:
    table = TableBlock(columns=("Аспект", "Скан 1", "Скан 2"), rows=(("Эскроу", "есть", "нет"),))
    document = _document(table, ParagraphBlock(text=_FUSED))

    aligned = SectionLabelsPolicy.apply(document)

    assert [block.type for block in aligned.blocks] == [
        "table",
        "heading",
        "paragraph",
        "heading",
        "paragraph",
    ]
    clean = _document(table, ParagraphBlock(text="Скан 1 подписан."))
    assert SectionLabelsPolicy.apply(clean) is clean


def test_align_recovers_sections_and_stamps_the_lead_heading_icon() -> None:
    table = TableBlock(columns=("Аспект", "Скан 1", "Скан 2"), rows=(("Эскроу", "есть", "нет"),))
    document = _document(table, ParagraphBlock(text=_FUSED))

    aligned = align_formatter_meta(document, _formatter_input())

    headings = [block for block in aligned.blocks if isinstance(block, HeadingBlock)]
    assert [heading.text for heading in headings] == ["Итоговый вывод", "Рекомендация"]
    assert headings[0].icon == "search"  # analysis lead heading chrome
    assert all(
        not SectionLabelsPolicy.has_fused_sections(block.text) for block in aligned.blocks if isinstance(block, ParagraphBlock)
    )
