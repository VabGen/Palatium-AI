"""Golden: a chart the user asked for survives the document path.

The `chart` prompt rule exists so a data-visualisation request comes back as a typed
block instead of a sentence. This case pins the deterministic half of that contract
(no LLM): a realistic provider payload — the numbers arrive as strings and one value
short — is repaired into a valid ``ChartBlock``, never silently dropped, projects to a
table in the legacy Markdown fallback, and reaches every exported file as a raster.

Why this shape: measured on the stand (2026-12-07), a chart request produced a
paragraph-only document while the exporters already rasterised charts. The seam is
emission, not export — so the golden test guards the contract the prompt now asks for.
"""

from __future__ import annotations

import io

import pytest

from docx import Document
from openpyxl import load_workbook
from PIL import Image

#: ``pypdf`` lives in the optional ``attachments`` extra (ADR-0039); a lean checkout must
#: still collect the golden suite instead of dying on import (owner item 4).
pytest.importorskip("pypdf")
from pypdf import PdfReader

from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.application.agents.formatter.layout_coercion import coerce_layout_fields
from palatium_ai.domain.content.content_document import (
    ChartBlock,
    ContentDocument,
    validate_content_block,
)
from palatium_ai.infrastructure.export.docx import ContentDocumentDocxExporter
from palatium_ai.infrastructure.export.pdf import ContentDocumentPdfExporter
from palatium_ai.infrastructure.export.xlsx import ContentDocumentXlsxExporter

_LABELS = ("январь", "февраль", "март", "апрель", "май", "июнь")

#: What a model actually emits: numbers as strings, one value short of the labels.
_RAW_PAYLOAD = {
    "meta": {
        "kind": "analysis",
        "citations": [],
        "formality": "neutral",
        "assumption": "none",
        "confidence": 1.0,
        "provenance": "not_applicable",
        "interaction": "none",
        "source_refs": [],
        "requires_review": False,
        "assumption_basis": None,
        "verbosity_budget": "standard",
    },
    "title": "Продажи по месяцам, первое полугодие",
    "blocks": [
        {"type": "paragraph", "text": "Март просел, июнь — максимум полугодия."},
        {
            "type": "chart",
            "kind": "bar",
            "labels": list(_LABELS),
            "series": [{"name": "Продажи, тыс. ₽", "values": ["120", "150", "90", "210", "180"]}],
            "title": "Продажи по месяцам",
        },
    ],
    "locale": "ru-RU",
    "actions": [],
    "schema_version": 1,
}


def _document() -> ContentDocument:
    coerced, fixes = coerce_layout_fields(_RAW_PAYLOAD)
    assert fixes == 1, "the ragged series must be repaired exactly once"
    document = ContentDocument.model_validate(coerced)
    for block in document.blocks:
        validate_content_block(block)
    return document


def _chart(document: ContentDocument) -> ChartBlock:
    charts = [block for block in document.blocks if isinstance(block, ChartBlock)]
    assert len(charts) == 1
    return charts[0]


def test_the_requested_chart_is_a_typed_block_with_aligned_series() -> None:
    chart = _chart(_document())
    assert chart.kind == "bar"
    assert chart.title == "Продажи по месяцам"
    assert chart.labels == _LABELS
    assert chart.series[0].values == (120.0, 150.0, 90.0, 210.0, 180.0, 0.0)


def test_the_chart_data_is_not_lost_on_the_markdown_fallback() -> None:
    markdown = document_to_markdown(_document())
    assert "| январь | 120" in markdown
    assert "| июнь | 0" in markdown


def test_every_export_embeds_the_chart_as_an_image() -> None:
    document = _document()

    pdf = PdfReader(io.BytesIO(ContentDocumentPdfExporter().export(document)))
    pdf_images = [
        obj
        for page in pdf.pages
        for obj in ((page.get("/Resources") or {}).get("/XObject") or {}).values()
        if obj.get_object().get("/Subtype") == "/Image"
    ]
    assert len(pdf_images) == 1

    docx = Document(io.BytesIO(ContentDocumentDocxExporter().export(document)))
    assert len(docx.inline_shapes) == 1

    workbook = load_workbook(io.BytesIO(ContentDocumentXlsxExporter().export(document)))
    chart_sheets = [sheet for sheet in workbook.sheetnames if sheet != "Ответ"]
    assert len(chart_sheets) == 1
    images = list(getattr(workbook[chart_sheets[0]], "_images", []) or [])
    assert len(images) == 1
    with Image.open(io.BytesIO(images[0]._data())) as image:
        assert image.size == (800, 500)
