# src/palatium_ai/infrastructure/export/docx.py

"""DOCX-рендер ContentDocument — та же проекция блоков, что и PDF (ADR-0018).

Один typed-документ, два носителя: PDF и DOCX читают ровно те же `ContentBlock`
и не добавляют содержания. Отличия только типовые для носителя: у DOCX есть
настоящие заголовки, таблица и горизонтальная линия, поэтому иконки (UI-токены)
не печатаются так же, как в PDF.

``python-docx`` поставляется без стабов, поэтому объекты пакета проходят как ``Any``:
единственный адаптер, который знает про эту библиотеку, — этот модуль. Домен и
презентация видят только ``ContentDocumentExporterPort.export``.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from docx import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from palatium_ai.domain.content import (
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentDocument,
    DividerBlock,
    FormulaBlock,
    HeadingBlock,
    KeyValueBlock,
    ListBlock,
    ParagraphBlock,
    StepsBlock,
    TableBlock,
    WidgetBlock,
    normalize_list_item_nesting,
)

#: Моноширинный шрифт code-блока; Word подставит свой, если имени нет в системе.
_MONO_FONT = "Consolas"
#: Один уровень вложенности списка в дюймах (0.25" ≈ 6 мм — читаемый отступ).
_NESTED_INDENT_IN = 0.25
_META_GREY = RGBColor(0x64, 0x64, 0x64)


class ContentDocumentDocxExporter:
    """Компилирует typed blocks в DOCX bytes (Word/LibreOffice open офлайн)."""

    def export(self, document: ContentDocument) -> bytes:
        """Сериализует ContentDocument в DOCX (Unicode по умолчанию)."""
        docx = DocxDocument()
        if document.title:
            docx.add_heading(document.title, level=0)
        for block in document.blocks:
            _render_block(docx, block)
        _render_meta(docx, document)
        buffer = BytesIO()
        docx.save(buffer)
        return buffer.getvalue()


def _render_meta(docx: Any, document: ContentDocument) -> None:
    """Служебная строка та же, что у PDF: локаль и уверенность, без текста ответа."""
    paragraph = docx.add_paragraph()
    run = paragraph.add_run(f"locale={document.locale} · confidence={document.meta.confidence:.2f}")
    run.font.size = Pt(9)
    run.font.color.rgb = _META_GREY


def _render_block(docx: Any, block: object) -> None:
    """Диспетчер блоков DOCX (порядок тот же, что в PDF)."""
    handlers = (
        _render_heading,
        _render_paragraph,
        _render_list,
        _render_table,
        _render_callout,
        _render_code,
        _render_formula,
        _render_kv,
        _render_steps,
        _render_chart,
        _render_divider,
        _render_widget,
    )
    for handler in handlers:
        if handler(docx, block):
            return


def _render_heading(docx: Any, block: object) -> bool:
    if not isinstance(block, HeadingBlock):
        return False
    docx.add_heading(block.text, level=block.level)
    return True


def _render_paragraph(docx: Any, block: object) -> bool:
    if not isinstance(block, ParagraphBlock):
        return False
    docx.add_paragraph(block.text)
    return True


def _render_list(docx: Any, block: object) -> bool:
    if not isinstance(block, ListBlock):
        return False
    for index, item in enumerate(block.items, start=1):
        # Маркер печатается как текст, а не стилем Word: «List Number» продолжает
        # нумерацию через несколько блоков, а экспорт обязан совпадать с PDF.
        prefix = f"{index}." if block.style == "ordered" else "-"
        text, level = normalize_list_item_nesting(item.text, item.level)
        paragraph = docx.add_paragraph()
        if level:
            paragraph.paragraph_format.left_indent = Inches(_NESTED_INDENT_IN * level)
        if item.emphasis:
            emphasis = paragraph.add_run(f"{item.emphasis} — ")
            emphasis.bold = True
        paragraph.add_run(f"{prefix} {text}")
    return True


def _render_table(docx: Any, block: object) -> bool:
    if not isinstance(block, TableBlock):
        return False
    table = docx.add_table(rows=1, cols=len(block.columns))
    table.style = "Table Grid"
    header = table.rows[0].cells
    for position, name in enumerate(block.columns):
        header[position].text = name
        for run in header[position].paragraphs[0].runs:
            run.bold = True
    for row in block.rows:
        cells = table.add_row().cells
        for position, cell in enumerate(row):
            cells[position].text = str(cell)
    return True


def _render_callout(docx: Any, block: object) -> bool:
    if not isinstance(block, CalloutBlock):
        return False
    paragraph = docx.add_paragraph()
    title = f"[{block.tone}] {block.title}: " if block.title else f"[{block.tone}] "
    bold = paragraph.add_run(title)
    bold.bold = True
    paragraph.add_run(block.body)
    return True


def _render_code(docx: Any, block: object) -> bool:
    if not isinstance(block, CodeBlock):
        return False
    paragraph = docx.add_paragraph()
    label = f"{block.filename} ({block.language})" if block.filename else block.language
    _append_lines(paragraph, f"[{label}]\n{block.content}", mono=True, size=9)
    return True


def _render_formula(docx: Any, block: object) -> bool:
    if not isinstance(block, FormulaBlock):
        return False
    docx.add_paragraph(f"Formula: {block.latex}")
    return True


def _render_kv(docx: Any, block: object) -> bool:
    if not isinstance(block, KeyValueBlock):
        return False
    for item in block.items:
        paragraph = docx.add_paragraph()
        label = paragraph.add_run(f"{item.label}: ")
        label.bold = True
        paragraph.add_run(item.value)
    return True


def _render_steps(docx: Any, block: object) -> bool:
    if not isinstance(block, StepsBlock):
        return False
    for index, item in enumerate(block.items, start=1):
        # Пустой статус не печатается: «(None)» выдумал бы состояние процесса.
        suffix = f" ({item.status})" if item.status else ""
        title = docx.add_paragraph()
        title.paragraph_format.space_after = Pt(0)
        run = title.add_run(f"{index}. {item.title}{suffix}")
        run.bold = True
        body = docx.add_paragraph(item.body)
        body.paragraph_format.left_indent = Inches(_NESTED_INDENT_IN)
    return True


def _render_chart(docx: Any, block: object) -> bool:
    if not isinstance(block, ChartBlock):
        return False
    title = block.title or "Chart"
    labels = ", ".join(block.labels)
    docx.add_paragraph(f"{title} [{block.kind}]: {labels}")
    for series in block.series:
        values = ", ".join(str(value) for value in series.values)
        docx.add_paragraph(f"  {series.name}: {values}")
    return True


def _render_divider(docx: Any, block: object) -> bool:
    if not isinstance(block, DividerBlock):
        return False
    paragraph = docx.add_paragraph()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "999999")
    borders.append(bottom)
    paragraph._p.get_or_add_pPr().append(borders)
    return True


def _render_widget(docx: Any, block: object) -> bool:
    if not isinstance(block, WidgetBlock):
        return False
    docx.add_paragraph(f"Widget {block.kind}: {block.title or block.ref_id}")
    return True


def _append_lines(paragraph: Any, text: str, *, mono: bool = False, size: int | None = None) -> None:
    r"""Пишет многострочный текст настоящими разрывами строк (не ``\n`` внутри run)."""
    lines = text.split("\n")
    for position, line in enumerate(lines):
        run = paragraph.add_run(line)
        if mono:
            run.font.name = _MONO_FONT
        if size is not None:
            run.font.size = Pt(size)
        if position < len(lines) - 1:
            run.add_break()
