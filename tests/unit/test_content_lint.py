"""Deterministic ContentDocument lint: valid schema, wrong answer for the user."""

from __future__ import annotations

from pathlib import Path

from palatium_ai.domain.content import (
    CalloutBlock,
    CodeBlock,
    ContentBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.content.lint import ContentLint
from palatium_ai.domain.content.lint.rules import _MAX_TABLE_COLUMNS


def _doc(
    *blocks: ContentBlock,
    source_refs: tuple[str, ...] = (),
    kind: str = "response",
) -> ContentDocument:
    # Default kind is ``response`` here so density lints (analysis/report/guide)
    # do not fire on generic residue/citation fixtures.
    return ContentDocument(
        locale="ru-RU",
        blocks=blocks,
        meta=DocumentMeta(confidence=0.9, source_refs=source_refs, kind=kind),  # type: ignore[arg-type]
    )


def test_clean_document_has_no_findings() -> None:
    document = _doc(
        HeadingBlock(text="Итоги"),
        ParagraphBlock(text="Встреча перенесена на 15:00."),
        ListBlock(items=(ListItem(text="Выслать протокол"),)),
    )

    assert ContentLint.run(document).findings == ()


def test_internal_field_name_is_an_error() -> None:
    document = _doc(ParagraphBlock(text="Поле attachment_context заполнено."))

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.severity, f.block_index) for f in findings] == [
        ("internal_marker_leak", "error", 0),
    ]


def test_code_block_is_verbatim_and_not_linted() -> None:
    document = _doc(CodeBlock(language="python", content="task_kind = 'plan'"))

    assert ContentLint.run(document).findings == ()


def test_page_marker_is_an_internal_leak() -> None:
    document = _doc(ParagraphBlock(text="Фрагмент [[page 4]] договора."))

    findings = ContentLint.run(document).findings

    assert [f.rule_id for f in findings] == ["internal_marker_leak"]


def test_citation_marker_within_source_count_is_fine() -> None:
    document = _doc(ParagraphBlock(text="Срок — 10 дней [1]."), source_refs=("dogovor.pdf",))

    assert ContentLint.run(document).findings == ()


def test_citation_marker_beyond_sources_is_dangling() -> None:
    document = _doc(ParagraphBlock(text="Срок — 10 дней [2]."), source_refs=("dogovor.pdf",))

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.block_index) for f in findings] == [("dangling_citation", 0)]


def test_citation_marker_without_any_sources_is_dangling() -> None:
    document = _doc(ParagraphBlock(text="Смотри [1]."))

    findings = ContentLint.run(document).findings

    assert [f.rule_id for f in findings] == ["dangling_citation"]


def test_adjacent_duplicate_paragraph_is_reported_once() -> None:
    document = _doc(
        ParagraphBlock(text="Встреча перенесена на 15:00."),
        ParagraphBlock(text="  встреча   перенесена на 15:00.  "),
    )

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.severity, f.block_index) for f in findings] == [
        ("duplicate_prose", "warning", 1),
    ]


def test_non_adjacent_duplicate_is_not_reported() -> None:
    document = _doc(
        ParagraphBlock(text="Один и тот же текст."),
        HeadingBlock(text="Раздел"),
        ParagraphBlock(text="Один и тот же текст."),
    )

    findings = ContentLint.run(document).findings

    assert [f.rule_id for f in findings] == []


def test_markdown_heading_inside_paragraph_is_residue() -> None:
    document = _doc(ParagraphBlock(text="## Итоги"))

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.severity) for f in findings] == [("markdown_residue", "error")]


def test_table_cell_enumeration_is_not_markdown_residue() -> None:
    document = _doc(TableBlock(columns=("№", "Пункт"), rows=(("1", "1. Введение"),)))

    assert ContentLint.run(document).findings == ()


def test_heading_without_body_is_empty_section() -> None:
    document = _doc(HeadingBlock(text="Итоги"), HeadingBlock(text="Рекомендации"))

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.block_index) for f in findings] == [
        ("empty_section", 0),
        ("empty_section", 1),
    ]


def test_heading_followed_by_callout_has_body() -> None:
    document = _doc(
        HeadingBlock(text="Итоги"),
        CalloutBlock(tone="info", body="Встреча перенесена."),
    )

    assert ContentLint.run(document).findings == ()


def test_report_counts_errors_separately_from_warnings() -> None:
    document = _doc(
        ParagraphBlock(text="## Итоги"),
        ParagraphBlock(text="## Итоги"),
    )

    report = ContentLint.run(document)

    assert report.error_count == 2
    assert len(report.findings) == 3  # residue ×2 + duplicate prose


def test_sparse_analysis_without_kv_or_nested_list() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            HeadingBlock(text="A", icon="search"),
            ParagraphBlock(text="Раздел A."),
            HeadingBlock(text="B", icon="search"),
            ParagraphBlock(text="Раздел B."),
            HeadingBlock(text="C", icon="search"),
            ParagraphBlock(text="Раздел C."),
        ),
        meta=DocumentMeta(confidence=0.9, kind="analysis"),
    )
    findings = ContentLint.run(document).findings
    assert any(f.rule_id == "sparse_analysis_structure" for f in findings)


def test_missing_section_icons_on_analysis() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            HeadingBlock(text="A"),
            ParagraphBlock(text="Тело A."),
            HeadingBlock(text="B", icon="search"),
            ParagraphBlock(text="Тело B."),
            HeadingBlock(text="C", icon="search"),
            ParagraphBlock(text="Тело C."),
        ),
        meta=DocumentMeta(confidence=0.9, kind="analysis"),
    )
    findings = ContentLint.run(document).findings
    assert any(f.rule_id == "missing_section_icons" for f in findings)


def test_missing_section_icons_ignores_a_single_titled_answer() -> None:
    """One heading is a title, not sections: chrome would be noise (golden-set gate)."""
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            HeadingBlock(text="Итоги встречи"),
            ParagraphBlock(text="Встреча перенесена на 15:00."),
        ),
        meta=DocumentMeta(confidence=0.9, kind="report"),
    )
    findings = ContentLint.run(document).findings
    assert all(f.rule_id != "missing_section_icons" for f in findings)


def test_missing_section_icons_allows_plain_later_headings() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            HeadingBlock(text="Обзор", icon="search"),
            ParagraphBlock(text="Введение."),
            HeadingBlock(text="Факты"),
            ParagraphBlock(text="Детали."),
        ),
        meta=DocumentMeta(confidence=0.9, kind="analysis"),
    )
    findings = ContentLint.run(document).findings
    assert all(f.rule_id != "missing_section_icons" for f in findings)


def test_undivided_dense_answer_is_measured() -> None:
    """A dense answer with no heading at all is the wall of text the user sees."""
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Скан 1 защищён лучше. " * 30),),
        meta=DocumentMeta(confidence=0.9, kind="analysis"),
    )

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.block_index) for f in findings] == [("undivided_dense_answer", None)]


def test_short_dense_answer_needs_no_sections() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Встреча перенесена на 15:00."),),
        meta=DocumentMeta(confidence=0.9, kind="analysis"),
    )

    assert ContentLint.run(document).findings == ()


def test_undivided_rule_is_scoped_to_dense_kinds() -> None:
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="Скан 1 защищён лучше. " * 30),),
        meta=DocumentMeta(confidence=0.9, kind="response"),
    )

    assert ContentLint.run(document).findings == ()


def test_fused_sections_paragraph_is_measured() -> None:
    """The streaming path cannot split painted blocks — the fused paragraph is a signal."""
    document = _doc(
        ParagraphBlock(
            text=(
                "**Итоговый вывод:** Скан 1 защищён лучше, есть эскроу и бремя доказывания. "
                "**Рекомендация:** ориентироваться на Скан 1."
            )
        )
    )

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.block_index) for f in findings] == [("fused_sections", 0)]


def test_single_bold_lead_is_not_a_fused_section() -> None:
    document = _doc(ParagraphBlock(text="**Важно:** согласовать редакцию до пятницы."))

    assert ContentLint.run(document).findings == ()


# --- reading order and mobile parity (metrics only, answer never changes) -------------


def test_heading_level_jump_is_measured() -> None:
    """H1 → H3 skips a level: the outline a reader skims is not the one announced."""
    document = _doc(
        HeadingBlock(level=1, text="Разбор договора"),
        ParagraphBlock(text="Общая часть."),
        HeadingBlock(level=3, text="Риски"),
        ParagraphBlock(text="Индексация не ограничена."),
    )

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.severity, f.block_index) for f in findings] == [("heading_level_skip", "warning", 2)]


def test_heading_level_step_by_one_is_fine() -> None:
    document = _doc(
        HeadingBlock(level=1, text="Разбор договора"),
        ParagraphBlock(text="Общая часть."),
        HeadingBlock(level=2, text="Риски"),
        ParagraphBlock(text="Индексация не ограничена."),
        HeadingBlock(level=3, text="Детали"),
        ParagraphBlock(text="Пункт 4.2."),
    )

    assert ContentLint.run(document).findings == ()


def test_wide_table_is_measured() -> None:
    """Five columns need ~620px: a 390px viewport must scroll sideways mid-row."""
    document = _doc(
        TableBlock(
            columns=("Признак", "Скан 1", "Скан 2", "Скан 3", "Скан 4"),
            rows=(("Срок", "10 дней", "14 дней", "30 дней", "60 дней"),),
        ),
    )

    findings = ContentLint.run(document).findings

    assert [(f.rule_id, f.severity, f.block_index) for f in findings] == [("table_too_wide", "warning", 0)]


def test_comparison_table_at_the_column_floor_is_fine() -> None:
    document = _doc(
        HeadingBlock(text="Сравнение сканов", icon="search"),
        TableBlock(
            columns=("Признак", "Скан 1", "Скан 2", "Скан 3"),
            rows=(("Срок", "10 дней", "14 дней", "30 дней"),),
        ),
        ParagraphBlock(text="Вывод: Скан 1 быстрее."),
    )

    assert ContentLint.run(document).findings == ()


def test_the_wide_table_threshold_matches_the_renderer() -> None:
    """The lint measures the same column floor the client lays out.

    Two numbers decide one thing: this rule warns at >4 columns, and
    ``web/src/components/BlockRenderer.tsx`` switches to stacked cards at >4. If one
    moves without the other, the server either warns about a table that reads fine or
    stays silent about one that cannot be read on a phone (2026-11-21).
    """
    renderer = (Path(__file__).resolve().parents[2] / "web" / "src" / "components" / "BlockRenderer.tsx").read_text(
        encoding="utf-8"
    )
    assert f"const WIDE_TABLE_COLUMNS = {_MAX_TABLE_COLUMNS};" in renderer
