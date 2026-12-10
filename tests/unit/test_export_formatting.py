# tests/unit/test_export_formatting.py

"""Печатный вид выгрузок (ADR-0018/0041): формат — это носитель, а не второй писатель.

Проверяется ровно то, что пользователь видит после «Скачать»: A4 и поля в DOCX,
повтор шапки таблицы, фон врезки/кода, формат чисел и фильтр в XLSX, нумерация
страниц в PDF. Содержание не проверяется — за него отвечают тесты паритета.
"""

from __future__ import annotations

import io
import zipfile

import pytest

from docx import Document as DocxDocument
from openpyxl import load_workbook

#: ``pypdf`` is the optional ``attachments`` extra (ADR-0039). A lean checkout is the
#: default ``uv sync``; skipping here keeps the rest of this module honest instead of
#: failing collection with ModuleNotFoundError (owner item 4).
pytest.importorskip("pypdf")
from pypdf import PdfReader

from palatium_ai.domain.content import (
    CalloutBlock,
    CodeBlock,
    ContentDocument,
    DocumentMeta,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.infrastructure.export.docx import ContentDocumentDocxExporter
from palatium_ai.infrastructure.export.pdf import ContentDocumentPdfExporter
from palatium_ai.infrastructure.export.xlsx import ContentDocumentXlsxExporter


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title="Отчёт по обращению",
        blocks=(
            ParagraphBlock(text="Короткое введение."),
            TableBlock(
                columns=("Реквизит", "Значение"),
                rows=(("Площадь", "1200"), ("Доля", "1.5")),
            ),
            CalloutBlock(tone="warning", title="Проверить", body="Плейсхолдер <ФИО>"),
            CodeBlock(language="text", content="line1\nline2"),
        ),
        meta=DocumentMeta(confidence=0.9),
    )


def _document_xml(payload: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


def test_docx_page_is_a4_with_print_margins() -> None:
    """A4 и поля: файл открывают, чтобы печатать и подписывать, а не только читать."""
    document = DocxDocument(io.BytesIO(ContentDocumentDocxExporter().export(_document())))
    section = document.sections[0]

    # Word хранит размер в twips, поэтому миллиметры сравниваются с допуском.
    assert section.page_width.mm == pytest.approx(210, abs=0.1)
    assert section.page_height.mm == pytest.approx(297, abs=0.1)
    assert section.left_margin.mm == pytest.approx(25, abs=0.1)
    assert section.right_margin.mm == pytest.approx(20, abs=0.1)
    assert section.top_margin.mm == pytest.approx(20, abs=0.1)
    assert section.bottom_margin.mm == pytest.approx(20, abs=0.1)


def test_docx_table_header_repeats_and_rows_are_shaded() -> None:
    """Шапка повторяется на новой странице; строки читаются без стилей Word."""
    xml = _document_xml(ContentDocumentDocxExporter().export(_document()))

    assert "w:tblHeader" in xml
    assert "F1F3F5" in xml  # шапка
    assert "FAFBFC" in xml  # зебра


def test_docx_callout_and_code_are_visually_separated() -> None:
    """Врезка и код — не проза: фон и цветная линейка остаются в файле."""
    xml = _document_xml(ContentDocumentDocxExporter().export(_document()))

    assert "F8F9FA" in xml  # фон врезки
    assert "F3F4F6" in xml  # фон кода
    assert "F08C00" in xml  # линейка врезки тона «warning»
    assert "w:left" in xml


def test_xlsx_numbers_keep_a_display_format() -> None:
    """Число остаётся числом (ADR-0041), но печатается с разделителями разрядов."""
    payload = ContentDocumentXlsxExporter().export(_document())
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[workbook.sheetnames[1]]  # type: ignore[index]

    assert sheet["B2"].value == 1200
    assert sheet["B2"].number_format == "#,##0"
    assert sheet["B3"].value == 1.5
    assert sheet["B3"].number_format == "#,##0.00"


def test_xlsx_table_sheet_is_printable() -> None:
    """Фильтр по шапке, повтор шапки и подгонка ширины — лист готов к печати."""
    payload = ContentDocumentXlsxExporter().export(_document())
    workbook = load_workbook(io.BytesIO(payload))
    sheet = workbook[workbook.sheetnames[1]]  # type: ignore[index]

    assert sheet.auto_filter.ref == "A1:B3"
    assert sheet.print_title_rows == "$1:$1"
    assert sheet.page_setup.orientation == "landscape"
    assert sheet.page_setup.fitToWidth == 1


def test_pdf_pages_are_numbered() -> None:
    """Подвал страницы: распечатанный ответ не теряет порядок листов."""
    payload = ContentDocumentPdfExporter().export(_document())
    text = PdfReader(io.BytesIO(payload)).pages[0].extract_text()

    assert "1 / 1" in text
