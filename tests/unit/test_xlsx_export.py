# tests/unit/test_xlsx_export.py

"""XLSX export (ADR-0041): the same typed document on a spreadsheet carrier.

Что проверяется: книга — настоящий OOXML-контейнер, каждый блок доехал без
выдуманного текста, числа записаны числами, а «похожие на числа» коды — нет,
листы не сталкиваются именами, картинка графика упакована в ``xl/media``.
"""

from __future__ import annotations

import io
import zipfile

import pytest

from openpyxl import load_workbook

from palatium_ai.application.services.document_export_service import (
    DocumentExportService,
    ExportFormatUnavailableError,
)
from palatium_ai.domain.content import (
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentDocument,
    DividerBlock,
    DocumentMeta,
    FormulaBlock,
    HeadingBlock,
    KeyValueBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    StepItem,
    StepsBlock,
    TableBlock,
    WidgetBlock,
)
from palatium_ai.domain.content.content_document import ChartSeries, KeyValueItem
from palatium_ai.infrastructure.export.xlsx import ContentDocumentXlsxExporter
from palatium_ai.presentation.api.routers.documents import _content_disposition


def _document(
    *,
    locale: str = "ru-RU",
    blocks: tuple[object, ...] | None = None,
) -> ContentDocument:
    return ContentDocument(
        locale=locale,
        title="Возражения на заявление",
        blocks=blocks
        if blocks is not None
        else (
            HeadingBlock(level=2, text="Основания"),
            ParagraphBlock(text="Иванова Мария Петровна, кад. 12:34:5678901:234."),
            ListBlock(
                style="ordered",
                items=(
                    ListItem(text="ЗК РФ ст. 39.3", emphasis="Вариант 1"),
                    ListItem(text="вложенный пункт", level=1),
                ),
            ),
            TableBlock(columns=("Реквизит", "Значение"), rows=(("Площадь", "1200"), ("Код", "007"))),
            ChartBlock(
                kind="bar",
                title="Динамика",
                labels=("2024", "2025"),
                series=(ChartSeries(name="Выручка", values=(1.5, 2.5)),),
            ),
            CalloutBlock(tone="warning", title="Проверить", body="Плейсхолдер <ФИО>"),
            CodeBlock(language="text", content="line1\nline2"),
            FormulaBlock(latex="S = a"),
            KeyValueBlock(items=(KeyValueItem(label="Срок", value="5 лет"),)),
            StepsBlock(items=(StepItem(title="Сбор", body="Собрать документы"),)),
            DividerBlock(),
            WidgetBlock(kind="edms_card", ref_id="42", title="Карточка"),
        ),
        meta=DocumentMeta(confidence=0.9),
    )


def _workbook(payload: bytes) -> object:
    return load_workbook(io.BytesIO(payload))


def _sheet_text(sheet: object) -> str:
    """Весь текст листа одной строкой — значение ячейки, а не адрес."""
    values = []
    for row in sheet.iter_rows(values_only=True):  # type: ignore[attr-defined]
        values.extend("" if cell is None else str(cell) for cell in row)
    return "\n".join(values)


def test_xlsx_export_produces_a_real_ooxml_container() -> None:
    payload = ContentDocumentXlsxExporter().export(_document())

    assert payload.startswith(b"PK")  # zip magic: a mislabelled PDF would fail here
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert "[Content_Types].xml" in archive.namelist()
        assert "xl/workbook.xml" in archive.namelist()


def test_overview_sheet_carries_every_prose_block_without_inventing_text() -> None:
    workbook = _workbook(ContentDocumentXlsxExporter().export(_document()))
    overview = workbook["Ответ"]  # type: ignore[index]
    text = _sheet_text(overview)

    for fragment in (
        "Возражения на заявление",
        "Основания",
        "Иванова Мария Петровна",
        "Вариант 1: ЗК РФ ст. 39.3",
        "    2. вложенный пункт",
        "Проверить: Плейсхолдер <ФИО>",
        "line1\nline2",
        "S = a",
        "Срок: 5 лет",
        "Сбор",
        "Карточка",
        "locale=ru-RU",
    ):
        assert fragment in text, fragment


def test_tables_and_charts_get_their_own_sheets_in_document_order() -> None:
    workbook = _workbook(ContentDocumentXlsxExporter().export(_document()))

    # Заголовок «Основания» даёт имя листу таблицы; график назван своим заголовком.
    assert workbook.sheetnames == ["Ответ", "Основания", "Динамика"]  # type: ignore[attr-defined]


def test_table_sheet_keeps_numbers_as_numbers_and_codes_as_text() -> None:
    workbook = _workbook(ContentDocumentXlsxExporter().export(_document()))
    sheet = workbook["Основания"]  # type: ignore[index]

    assert sheet["A1"].value == "Реквизит"
    assert sheet["B1"].value == "Значение"
    assert sheet["B2"].value == 1200
    assert isinstance(sheet["B2"].value, int)
    # «007» — код, а не число: конверсия потеряла бы ведущие нули.
    assert sheet["B3"].value == "007"
    assert sheet["B3"].data_type == "s"


def test_chart_sheet_keeps_the_data_and_embeds_the_same_png() -> None:
    payload = ContentDocumentXlsxExporter().export(_document())
    workbook = _workbook(payload)
    sheet = workbook["Динамика"]  # type: ignore[index]

    assert sheet["A1"].value == "Категория"
    assert sheet["B1"].value == "Выручка"
    assert [sheet["A2"].value, sheet["A3"].value] == ["2024", "2025"]
    assert [sheet["B2"].value, sheet["B3"].value] == [1.5, 2.5]

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert any(name.startswith("xl/media/") for name in archive.namelist())


def test_sheet_names_are_deduplicated_and_within_excel_limits() -> None:
    """Два блока под одним заголовком не должны столкнуться именем листа."""
    document = _document(
        blocks=(
            HeadingBlock(level=2, text="Итоги"),
            TableBlock(columns=("A",), rows=(("1",),)),
            TableBlock(columns=("A",), rows=(("2",),)),
        )
    )
    workbook = _workbook(ContentDocumentXlsxExporter().export(document))

    assert workbook.sheetnames == ["Ответ", "Итоги", "Итоги (2)"]  # type: ignore[attr-defined]
    assert all(len(name) <= 31 for name in workbook.sheetnames)  # type: ignore[attr-defined]


def test_long_sheet_name_is_cut_by_word_and_marked() -> None:
    """Заголовок-фраза не должен превращаться в обрубок слова без пометки."""
    document = _document(
        blocks=(
            HeadingBlock(level=2, text="Относительная волатильность VIX против реализованной"),
            TableBlock(columns=("A",), rows=(("1",),)),
        )
    )
    workbook = _workbook(ContentDocumentXlsxExporter().export(document))

    name = workbook.sheetnames[1]  # type: ignore[attr-defined]
    assert len(name) <= 31
    assert name.endswith("…")
    assert not name.endswith(" …")


def test_unfaithful_chart_still_keeps_its_data_on_the_sheet() -> None:
    """График без картинки — не потерянный график: данные на листе остаются."""
    document = _document(
        blocks=(
            ChartBlock(
                kind="pie",
                title="Доли",
                labels=("a",),
                series=(
                    ChartSeries(name="one", values=(1.0,)),
                    ChartSeries(name="two", values=(2.0,)),
                ),
            ),
        )
    )
    payload = ContentDocumentXlsxExporter().export(document)

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert not any(name.startswith("xl/media/") for name in archive.namelist())
    sheet = _workbook(payload)["Доли"]  # type: ignore[index]
    assert sheet["A2"].value == "a"
    assert [sheet["B1"].value, sheet["C1"].value] == ["one", "two"]


def test_english_locale_gets_english_sheet_labels() -> None:
    workbook = _workbook(ContentDocumentXlsxExporter().export(_document(locale="en-US")))

    assert workbook.sheetnames[0] == "Answer"  # type: ignore[attr-defined]


class _PdfOnlyExporter:
    """Stand-in for the PDF adapter: the service must not reuse it for XLSX."""

    def export(self, document: ContentDocument) -> bytes:
        _ = document
        return b"%PDF-1.4"


def test_xlsx_export_requires_an_xlsx_exporter() -> None:
    """Fail-closed: a ``.xlsx`` download never carries another format's bytes."""
    service = DocumentExportService(_PdfOnlyExporter())

    with pytest.raises(ExportFormatUnavailableError):
        service.export_xlsx(_document())


def test_content_disposition_names_the_xlsx_format() -> None:
    header = _content_disposition("Привет", suffix="xlsx")

    header.encode("latin-1")  # Starlette encodes headers as latin-1 — must not raise
    assert 'filename="palatium-answer.xlsx"' in header
    assert header.endswith(".xlsx")
