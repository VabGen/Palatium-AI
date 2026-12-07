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
from docx.shared import Inches, Mm, Pt, RGBColor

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
from palatium_ai.infrastructure.export.charts import render_chart_png

#: Моноширинный шрифт code-блока; Word подставит свой, если имени нет в системе.
_MONO_FONT = "Consolas"
#: Один уровень вложенности списка в дюймах (0.25" ≈ 6 мм — читаемый отступ).
_NESTED_INDENT_IN = 0.25
_META_GREY = RGBColor(0x64, 0x64, 0x64)
#: Ширина картинки графика: чуть уже текстового поля A4, чтобы не вылезать за поля.
_CHART_WIDTH_IN = 6.0

#: A4 и поля печатного документа: ответ выгружают, чтобы распечатать или подписать.
_A4_WIDTH = Mm(210)
_A4_HEIGHT = Mm(297)
_MARGIN_LEFT = Mm(25)
_MARGIN_RIGHT = Mm(20)
_MARGIN_TOP = Mm(20)
_MARGIN_BOTTOM = Mm(20)

#: Фон служебных блоков: код и врезка отличаются от прозы, но не спорят с ней.
_CODE_FILL = "F3F4F6"
_CALLOUT_FILL = "F8F9FA"
_TABLE_HEADER_FILL = "F1F3F5"
_TABLE_ZEBRA_FILL = "FAFBFC"
#: Цвет левой линейки врезки по тону (те же четыре тона, что у `CalloutBlock`).
_CALLOUT_RULE = {
    "info": "4C6EF5",
    "success": "2F9E44",
    "warning": "F08C00",
    "danger": "E03131",
}


class ContentDocumentDocxExporter:
    """Компилирует typed blocks в DOCX bytes (Word/LibreOffice open офлайн)."""

    def export(self, document: ContentDocument) -> bytes:
        """Сериализует ContentDocument в DOCX (Unicode по умолчанию)."""
        docx = DocxDocument()
        _setup_page(docx)
        if document.title:
            docx.core_properties.title = document.title
            docx.add_heading(document.title, level=0)
        for block in document.blocks:
            _render_block(docx, block)
        _render_meta(docx, document)
        buffer = BytesIO()
        docx.save(buffer)
        return buffer.getvalue()


def _setup_page(docx: Any) -> None:
    """A4 + печатные поля + базовый стиль: документ читают на бумаге и в Word."""
    for section in docx.sections:
        section.page_width = _A4_WIDTH
        section.page_height = _A4_HEIGHT
        section.left_margin = _MARGIN_LEFT
        section.right_margin = _MARGIN_RIGHT
        section.top_margin = _MARGIN_TOP
        section.bottom_margin = _MARGIN_BOTTOM
    normal = docx.styles["Normal"]
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15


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
        # Висячий отступ: перенос строки продолжается под текстом, а не под маркером.
        paragraph.paragraph_format.left_indent = Inches(_NESTED_INDENT_IN * (level + 1))
        paragraph.paragraph_format.first_line_indent = Inches(-_NESTED_INDENT_IN)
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
    table.autofit = True
    header = table.rows[0].cells
    for position, name in enumerate(block.columns):
        header[position].text = name
        _shade_cell(header[position], _TABLE_HEADER_FILL)
        for run in header[position].paragraphs[0].runs:
            run.bold = True
    _repeat_header_row(table.rows[0])
    for row_index, row in enumerate(block.rows, start=1):
        cells = table.add_row().cells
        for position, cell in enumerate(row):
            cells[position].text = str(cell)
            if row_index % 2 == 0:
                _shade_cell(cells[position], _TABLE_ZEBRA_FILL)
    return True


def _render_callout(docx: Any, block: object) -> bool:
    if not isinstance(block, CalloutBlock):
        return False
    paragraph = docx.add_paragraph()
    _shade_paragraph(paragraph, _CALLOUT_FILL)
    _left_rule(paragraph, _CALLOUT_RULE.get(block.tone, _CALLOUT_RULE["info"]))
    title = f"[{block.tone}] {block.title}: " if block.title else f"[{block.tone}] "
    bold = paragraph.add_run(title)
    bold.bold = True
    paragraph.add_run(block.body)
    return True


def _render_code(docx: Any, block: object) -> bool:
    if not isinstance(block, CodeBlock):
        return False
    paragraph = docx.add_paragraph()
    _shade_paragraph(paragraph, _CODE_FILL)
    _left_rule(paragraph, "9AA4B2")
    paragraph.paragraph_format.keep_together = True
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
    image = render_chart_png(block)
    if image is not None:
        docx.add_picture(BytesIO(image), width=Inches(_CHART_WIDTH_IN))
        return True
    return _write_chart_data(docx, block)


def _write_chart_data(docx: Any, block: ChartBlock) -> bool:
    """Текстовый дамп графика: если картинка невозможна, данные всё равно печатаются."""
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


def _shade_cell(cell: Any, fill: str) -> None:
    """Заливка ячейки таблицы (``w:shd``) — шапка и зебра читаются без стилей Word."""
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def _shade_paragraph(paragraph: Any, fill: str) -> None:
    """Фон абзаца: код и врезка визуально отделены от прозы."""
    properties = paragraph._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def _left_rule(paragraph: Any, color: str) -> None:
    """Цветная линейка слева — маркер врезки/кода без картинок и таблиц."""
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "24")
    left.set(qn("w:space"), "8")
    left.set(qn("w:color"), color)
    borders.append(left)
    properties.append(borders)


def _repeat_header_row(row: Any) -> None:
    """Шапка таблицы повторяется на новой странице (``w:tblHeader``)."""
    properties = row._tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    properties.append(header)
