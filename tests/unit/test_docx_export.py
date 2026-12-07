"""DOCX export parity (ADR-0018): one ContentDocument, two carriers, no second writer."""

from __future__ import annotations

import io
import zipfile

import pytest

from defusedxml import ElementTree
from docx import Document as DocxDocument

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
from palatium_ai.infrastructure.export.docx import ContentDocumentDocxExporter
from palatium_ai.presentation.api.routers.documents import _content_disposition


def _every_block_document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title="Проект ответа на заявление",
        blocks=(
            HeadingBlock(level=2, text="Основания"),
            ParagraphBlock(text="Иванова Мария Петровна, кад. 12:34:5678901:234."),
            ListBlock(
                style="ordered",
                items=(
                    ListItem(text="ЗК РФ ст. 39.3", emphasis="Вариант 1"),
                    ListItem(text="ГК РФ ст. 262", emphasis="Вариант 2"),
                    ListItem(text="вложенный пункт", level=1),
                ),
            ),
            TableBlock(columns=("Реквизит", "Значение"), rows=(("Площадь", "1200 кв. м"),)),
            CalloutBlock(tone="warning", title="Проверить", body="Плейсхолдер <ФИО>"),
            CodeBlock(language="text", content="line1\nline2"),
            FormulaBlock(latex="S = a"),
            KeyValueBlock(items=(KeyValueItem(label="Срок", value="5 лет"),)),
            StepsBlock(items=(StepItem(title="Сбор", body="Собрать документы"),)),
            ChartBlock(kind="bar", labels=("a", "b"), series=(ChartSeries(name="s", values=(1.0, 2.0)),)),
            DividerBlock(),
            WidgetBlock(kind="edms_card", ref_id="42", title="Карточка"),
        ),
        meta=DocumentMeta(confidence=0.9),
    )


def _document_xml(payload: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


def _document_text(payload: bytes) -> str:
    """Text of every run in the document, unescaped — Word markup is not the assertion."""
    xml = _document_xml(payload)
    root = ElementTree.fromstring(xml)
    return "".join(root.itertext())


def test_docx_export_produces_a_real_ooxml_container() -> None:
    payload = ContentDocumentDocxExporter().export(_every_block_document())

    assert payload.startswith(b"PK")  # zip magic: a mislabelled PDF would fail here
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert "[Content_Types].xml" in archive.namelist()
        assert "word/document.xml" in archive.namelist()


def test_docx_export_carries_every_block_without_inventing_text() -> None:
    text = _document_text(ContentDocumentDocxExporter().export(_every_block_document()))

    for fragment in (
        "Проект ответа на заявление",
        "Иванова Мария Петровна",
        "ЗК РФ ст. 39.3",
        "Вариант 2",
        "1200 кв. м",
        "Проверить",
        "Плейсхолдер <ФИО>",
        "line1",
        "Formula: S = a",
        "Срок:",
        "Сбор",
        "Widget edms_card",
        "locale=ru-RU",
    ):
        assert fragment in text, fragment


def test_docx_steps_omit_absent_status() -> None:
    """An absent process state is not printed as ``(None)`` — same rule as PDF."""
    xml = _document_xml(ContentDocumentDocxExporter().export(_every_block_document()))

    assert "(None)" not in xml


def test_docx_embeds_a_faithful_chart_as_a_picture() -> None:
    """График печатается картинкой; данные описанием уже не дублируются."""
    payload = ContentDocumentDocxExporter().export(_every_block_document())
    document = DocxDocument(io.BytesIO(payload))

    assert len(document.inline_shapes) == 1
    xml = _document_xml(payload)
    assert "[bar]" not in xml  # старый текстовый дамп не остаётся рядом с картинкой
    assert "Выручка" not in xml  # легенда живёт в картинке, а не в абзацах


def test_docx_falls_back_to_chart_data_when_a_picture_is_impossible() -> None:
    """Круговой график по двум сериям: картинку не рисуем, данные не теряем."""
    document = ContentDocument(
        locale="ru-RU",
        blocks=(
            ChartBlock(
                kind="pie",
                labels=("a", "b"),
                series=(
                    ChartSeries(name="one", values=(1.0, 2.0)),
                    ChartSeries(name="two", values=(3.0, 4.0)),
                ),
            ),
        ),
        meta=DocumentMeta(confidence=0.9),
    )
    payload = ContentDocumentDocxExporter().export(document)

    assert len(DocxDocument(io.BytesIO(payload)).inline_shapes) == 0
    text = _document_text(payload)
    assert "one: 1.0, 2.0" in text
    assert "two: 3.0, 4.0" in text


class _PdfOnlyExporter:
    """Stand-in for the PDF adapter: the service must not reuse it for DOCX."""

    def export(self, document: ContentDocument) -> bytes:
        _ = document
        return b"%PDF-1.4"


def test_docx_export_requires_a_docx_exporter() -> None:
    """Fail-closed: a ``.docx`` download never carries another format's bytes."""
    service = DocumentExportService(_PdfOnlyExporter())

    with pytest.raises(ExportFormatUnavailableError):
        service.export_docx(_every_block_document())


def test_content_disposition_names_the_docx_format() -> None:
    header = _content_disposition("Привет", suffix="docx")

    header.encode("latin-1")  # Starlette encodes headers as latin-1 — must not raise
    assert 'filename="palatium-answer.docx"' in header
    assert "%D0%9F" in header
    assert header.endswith(".docx")
