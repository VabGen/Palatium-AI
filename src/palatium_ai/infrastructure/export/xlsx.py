# src/palatium_ai/infrastructure/export/xlsx.py

"""XLSX-рендер ContentDocument — третий носитель той же проекции (ADR-0018/0041).

Один typed-документ, три носителя: PDF, DOCX и XLSX читают ровно те же
`ContentBlock` и не добавляют содержания. Отличие XLSX — не типографика, а
сетка, поэтому блоки разложены так:

* лист «Ответ» — повествование в порядке документа (тип блока + текст);
  таблицы и графики на его месте отмечены строкой-ссылкой на свой лист;
* по листу на `TableBlock` — шапка в первой строке, числа записаны числами;
* по листу на `ChartBlock` — таблица данных и, если график можно нарисовать
  честно, та же картинка, что уходит в PDF/DOCX.

Числовая конверсия намеренно узкая: в число превращается только строка без
разделителей и без ведущих нулей (`-12.5` — да, `007`, `1 200`, `12%` — нет),
потому что «красивое» число, потерявшее формат, хуже текстовой ячейки.

``openpyxl`` не поставляет стабов, поэтому объекты книги проходят как ``Any``:
единственный адаптер, который знает про эту библиотеку, — этот модуль. Домен и
презентация видят только ``ContentDocumentExporterPort.export``.
"""

from __future__ import annotations

import re

from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Final

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XlImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from palatium_ai.domain.content import (
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentDocument,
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

#: Строка-число: до 15 цифр в целой части (граница точного double в Excel).
_NUMBER = re.compile(r"^[+-]?\d{1,15}(?:\.\d{1,15})?$")
#: Символы, запрещённые в имени листа самим Excel.
_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")

_SHEET_NAME_LIMIT: Final = 31
_MAX_COLUMN_WIDTH: Final = 60
_MIN_COLUMN_WIDTH: Final = 10
_CHART_IMAGE_WIDTH_PX: Final = 720
_CHART_IMAGE_HEIGHT_PX: Final = 450

_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill(fill_type="solid", start_color="F1F3F5", end_color="F1F3F5")
_TITLE_FONT = Font(bold=True, size=14)
_META_FONT = Font(size=9, color="6E7681")
_WRAP_TOP = Alignment(wrap_text=True, vertical="top")


@dataclass(frozen=True)
class _Labels:
    """Подписи структуры листа; выбраны по локали документа, не по локали UI."""

    answer: str
    table: str
    chart: str
    heading: str
    paragraph: str
    list: str
    callout: str
    code: str
    formula: str
    field: str
    step: str
    widget: str
    block_column: str
    content_column: str
    category_column: str
    fallback_sheet: str
    see_sheet: str


_RU = _Labels(
    answer="Ответ",
    table="Таблица",
    chart="График",
    heading="Заголовок",
    paragraph="Абзац",
    list="Список",
    callout="Врезка",
    code="Код",
    formula="Формула",
    field="Параметр",
    step="Шаг",
    widget="Виджет",
    block_column="Блок",
    content_column="Содержание",
    category_column="Категория",
    fallback_sheet="Лист",
    see_sheet="см. лист «{}»",
)

_EN = _Labels(
    answer="Answer",
    table="Table",
    chart="Chart",
    heading="Heading",
    paragraph="Paragraph",
    list="List",
    callout="Callout",
    code="Code",
    formula="Formula",
    field="Field",
    step="Step",
    widget="Widget",
    block_column="Block",
    content_column="Content",
    category_column="Category",
    fallback_sheet="Sheet",
    see_sheet='see sheet "{}"',
)


class _SheetNames:
    """Выдаёт имена листов: лимит Excel 31 символ и запрет дублей без учёта регистра."""

    def __init__(self, fallback: str) -> None:
        self._fallback = fallback
        self._used: set[str] = set()

    def take(self, raw: str | None) -> str:
        cleaned = _INVALID_SHEET_CHARS.sub(" ", raw or "").strip().strip("'").strip()
        base = _sheet_base(cleaned or self._fallback)
        candidate = base
        index = 2
        while candidate.casefold() in self._used:
            suffix = f" ({index})"
            candidate = base[: _SHEET_NAME_LIMIT - len(suffix)] + suffix
            index += 1
        self._used.add(candidate.casefold())
        return candidate


def _sheet_base(cleaned: str) -> str:
    """Имя листа: лимит Excel 31 символ; длинное режем по слову и помечаем многоточием."""
    if len(cleaned) <= _SHEET_NAME_LIMIT:
        return cleaned
    cut = cleaned[: _SHEET_NAME_LIMIT - 1]
    space = cut.rfind(" ")
    if space >= _SHEET_NAME_LIMIT // 2:  # режем по слову, а не посреди слова
        cut = cut[:space]
    return f"{cut.rstrip()}…"


class ContentDocumentXlsxExporter:
    """Компилирует typed blocks в XLSX bytes (Excel/LibreOffice/Numbers)."""

    def export(self, document: ContentDocument) -> bytes:
        """Сериализует ContentDocument в книгу Excel."""
        sheet_labels = _EN if document.locale.lower().startswith("en") else _RU
        names = _SheetNames(sheet_labels.fallback_sheet)
        workbook = Workbook()
        overview: Any = workbook.active
        overview.title = names.take(sheet_labels.answer)

        row = _write_overview_header(overview, document, sheet_labels)
        row = _write_overview_blocks(workbook, overview, names, document, sheet_labels, row)
        _write_meta(overview, document, row)
        overview.column_dimensions["A"].width = 22
        overview.column_dimensions["B"].width = 90
        _fit_print_width(overview)

        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()


def _write_overview_header(overview: Any, document: ContentDocument, labels: _Labels) -> int:
    row = 1
    if document.title:
        cell = overview.cell(row=row, column=1, value=document.title)
        cell.font = _TITLE_FONT
        row += 2
    for column, text in ((1, labels.block_column), (2, labels.content_column)):
        cell = overview.cell(row=row, column=column, value=text)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    return row + 1


def _write_overview_blocks(
    workbook: Any,
    overview: Any,
    names: _SheetNames,
    document: ContentDocument,
    labels: _Labels,
    row: int,
) -> int:
    heading: str | None = None
    table_index = 0
    chart_index = 0
    for block in document.blocks:
        if isinstance(block, HeadingBlock):
            heading = block.text
        if isinstance(block, TableBlock):
            table_index += 1
            sheet = names.take(heading or f"{labels.table} {table_index}")
            _write_table_sheet(workbook, block, sheet)
            row = _write_overview_row(overview, row, labels.table, labels.see_sheet.format(sheet))
            continue
        if isinstance(block, ChartBlock):
            chart_index += 1
            sheet = names.take(block.title or f"{labels.chart} {chart_index}")
            _write_chart_sheet(workbook, block, sheet, labels)
            row = _write_overview_row(overview, row, labels.chart, labels.see_sheet.format(sheet))
            continue
        for kind, text in _prose_rows(block, labels):
            row = _write_overview_row(overview, row, kind, text)
    return row


def _write_overview_row(overview: Any, row: int, kind: str, text: str) -> int:
    overview.cell(row=row, column=1, value=kind).alignment = _WRAP_TOP
    overview.cell(row=row, column=2, value=text).alignment = _WRAP_TOP
    return row + 1


def _write_meta(overview: Any, document: ContentDocument, row: int) -> None:
    """Служебная строка та же, что у PDF/DOCX: локаль и уверенность, без текста ответа."""
    cell = overview.cell(
        row=row + 1,
        column=1,
        value=f"locale={document.locale} · confidence={document.meta.confidence:.2f}",
    )
    cell.font = _META_FONT


def _write_table_sheet(workbook: Any, block: TableBlock, sheet: str) -> None:
    worksheet = workbook.create_sheet(sheet)
    for column, name in enumerate(block.columns, start=1):
        cell = worksheet.cell(row=1, column=column, value=name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    for row_index, values in enumerate(block.rows, start=2):
        for column, text in enumerate(values, start=1):
            cell = worksheet.cell(row=row_index, column=column, value=_cell_value(text))
            cell.alignment = _WRAP_TOP
    worksheet.freeze_panes = "A2"
    _fit_columns(worksheet, len(block.columns))
    _finish_table_sheet(worksheet, columns=len(block.columns), rows=worksheet.max_row)


_NUMBER_FORMATS: Final = (
    (int, "#,##0"),
    (float, "#,##0.00"),
)


def _finish_table_sheet(worksheet: Any, *, columns: int, rows: int) -> None:
    """Печатный вид листа: формат чисел, фильтр по шапке, поля и повтор шапки.

    Формат — отображение, а не значение: ячейка остаётся числом (ADR-0041), и
    пересчёт в Excel её не теряет.
    """
    for row in worksheet.iter_rows(min_row=2, max_row=rows, max_col=columns):
        for cell in row:
            for kind, number_format in _NUMBER_FORMATS:
                if isinstance(cell.value, kind) and not isinstance(cell.value, bool):
                    cell.number_format = number_format
                    break
    if rows >= 1 and columns >= 1:
        worksheet.auto_filter.ref = f"A1:{get_column_letter(columns)}{rows}"
    worksheet.print_title_rows = "1:1"
    _fit_print_width(worksheet)


def _fit_print_width(worksheet: Any) -> None:
    """Печать: подгоняем ширину под страницу, иначе колонки уедут на второй лист."""
    worksheet.page_setup.orientation = "landscape"
    worksheet.page_setup.fitToWidth = 1
    worksheet.page_setup.fitToHeight = 0
    worksheet.sheet_properties.pageSetUpPr.fitToPage = True


def _write_chart_sheet(workbook: Any, block: ChartBlock, sheet: str, labels: _Labels) -> None:
    worksheet = workbook.create_sheet(sheet)
    head = worksheet.cell(row=1, column=1, value=labels.category_column)
    head.font = _HEADER_FONT
    head.fill = _HEADER_FILL
    for index, series in enumerate(block.series, start=2):
        cell = worksheet.cell(row=1, column=index, value=series.name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    for row_index, label in enumerate(block.labels, start=2):
        worksheet.cell(row=row_index, column=1, value=label).alignment = _WRAP_TOP
    for series_index, series in enumerate(block.series, start=2):
        for row_index, value in enumerate(series.values, start=2):
            worksheet.cell(row=row_index, column=series_index, value=value)
    _fit_columns(worksheet, len(block.series) + 1)
    image = render_chart_png(block)
    if image is not None:
        drawing = XlImage(BytesIO(image))
        drawing.width = _CHART_IMAGE_WIDTH_PX
        drawing.height = _CHART_IMAGE_HEIGHT_PX
        # Картинка правее таблицы данных: данные не прячутся под изображением.
        worksheet.add_image(drawing, f"{get_column_letter(len(block.series) + 2)}2")


def _prose_rows(block: object, labels: _Labels) -> list[tuple[str, str]]:
    """Пары «тип блока — текст» для листа «Ответ» (порядок документа сохраняется)."""
    for handler in _PROSE_HANDLERS:
        rows = handler(block, labels)
        if rows is not None:
            return rows
    return []  # divider: чистая типографика, содержания у него нет


def _heading_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, HeadingBlock):
        return None
    return [(f"{labels.heading} {block.level}", block.text)]


def _paragraph_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, ParagraphBlock):
        return None
    return [(labels.paragraph, block.text)]


def _list_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, ListBlock):
        return None
    rows: list[tuple[str, str]] = []
    for index, item in enumerate(block.items, start=1):
        marker = f"{index}." if block.style == "ordered" else "-"
        text, level = normalize_list_item_nesting(item.text, item.level)
        emphasis = f"{item.emphasis}: " if item.emphasis else ""
        rows.append((labels.list, f"{'    ' * level}{marker} {emphasis}{text}"))
    return rows


def _callout_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, CalloutBlock):
        return None
    text = f"{block.title}: {block.body}" if block.title else block.body
    return [(f"{labels.callout} ({block.tone})", text)]


def _code_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, CodeBlock):
        return None
    text = f"{block.filename}\n{block.content}" if block.filename else block.content
    return [(f"{labels.code} ({block.language})", text)]


def _formula_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, FormulaBlock):
        return None
    return [(labels.formula, block.latex)]


def _key_value_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, KeyValueBlock):
        return None
    return [(labels.field, f"{item.label}: {item.value}") for item in block.items]


def _steps_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, StepsBlock):
        return None
    rows: list[tuple[str, str]] = []
    for index, item in enumerate(block.items, start=1):
        suffix = f" ({item.status})" if item.status else ""
        rows.append((labels.step, f"{index}. {item.title}{suffix}\n{item.body}"))
    return rows


def _widget_rows(block: object, labels: _Labels) -> list[tuple[str, str]] | None:
    if not isinstance(block, WidgetBlock):
        return None
    text = block.title or block.ref_id
    if block.href:
        text = f"{text} — {block.href}"
    return [(f"{labels.widget} ({block.kind})", text)]


_PROSE_HANDLERS: tuple[Callable[[object, _Labels], list[tuple[str, str]] | None], ...] = (
    _heading_rows,
    _paragraph_rows,
    _list_rows,
    _callout_rows,
    _code_rows,
    _formula_rows,
    _key_value_rows,
    _steps_rows,
    _widget_rows,
)


def _cell_value(text: str) -> str | int | float:
    """Текст или настоящее число — только когда формат не теряется."""
    candidate = text.strip()
    if not _NUMBER.match(candidate):
        return text
    digits = candidate.lstrip("+-")
    if len(digits) > 1 and digits.startswith("0") and not digits.startswith("0."):
        return text  # «007», «+0» — это код, а не число
    if "." in candidate:
        return float(candidate)
    return int(candidate)


def _fit_columns(worksheet: Any, count: int) -> None:
    """Ширина по содержимому, но в разумных пределах (длинный текст переносится)."""
    for column in range(1, count + 1):
        longest = 0
        for row in range(1, worksheet.max_row + 1):
            value = worksheet.cell(row=row, column=column).value
            if value is None:
                continue
            longest = max(longest, min(len(str(value)), _MAX_COLUMN_WIDTH * 2))
        worksheet.column_dimensions[get_column_letter(column)].width = min(_MAX_COLUMN_WIDTH, max(_MIN_COLUMN_WIDTH, longest + 2))
