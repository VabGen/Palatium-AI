# tests/unit/test_requisite_layouts.py

"""Requisites layouts beyond «one row = one label:value pair».

Leases put the two parties in a two-column table («Сторона 1 / Сторона 2»), powers of
attorney list requisites as «Название: значение», and invoices put the number/date in the
page header. Each layout is built here with python-docx and read through the real parser,
then through the value-grounding extractor — never through an H1–H40 fixture, so the test
states the layout rule rather than a memorised document.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest

from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy
from palatium_ai.infrastructure.parsing.document_parser import DocxParser

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _document() -> Any:
    from docx import Document

    return Document()


def _two_column_contract() -> bytes:
    document = _document()
    document.add_paragraph("ДОГОВОР АРЕНДЫ № АР-66/2026")
    table = document.add_table(rows=3, cols=2)
    rows = (
        ("Сторона 1", "Сторона 2"),
        ("ООО «Альфа»", "ООО «Бета»"),
        ("УНП 100000111", "УНП 200000222"),
    )
    for row_index, cells in enumerate(rows):
        for column_index, value in enumerate(cells):
            table.cell(row_index, column_index).text = value
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _listed_requisites() -> bytes:
    document = _document()
    document.add_paragraph("ДОВЕРЕННОСТЬ № ДВ-9/26")
    for line in (
        "Доверитель: ООО «Альфа»",
        "Поверенный: ООО «Бета»",
        "Расчётный счёт: BY13UNBS00000000000000000407",
        "БИК: UNBSBY2X",
        "Банк: ОАО «Приорбанк»",
    ):
        document.add_paragraph(line, style="List Bullet")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _header_requisites() -> bytes:
    document = _document()
    document.add_paragraph("АКТ СВЕРКИ")
    document.sections[0].header.paragraphs[0].text = "Заказчик: ООО «Альфа»"
    document.sections[0].footer.paragraphs[0].text = "Счёт № 113 от 26.02.2026"
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


async def _parse(data: bytes) -> str:
    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="layout.docx")
    return parsed.pages[0].text


def _values(source: str, field: str) -> list[str]:
    hits = ValueGroundingPolicy.extract_field_hits(source, fields=(field,))
    return [hit.value for hit in hits]


@pytest.mark.asyncio()
async def test_two_column_party_table_keeps_each_value_under_its_header() -> None:
    """A «Сторона 1 / Сторона 2» table is two parties, not one label-less row."""
    pytest.importorskip("docx")
    text = await _parse(_two_column_contract())
    lines = [line for line in text.splitlines() if line.strip()]

    assert lines[0] == "ДОГОВОР АРЕНДЫ № АР-66/2026"
    assert lines[1] == "Сторона 1\tСторона 2"
    assert lines[2] == "ООО «Альфа»\tООО «Бета»"

    parties = _values(text, "parties")
    assert any("ООО «Альфа»" in value for value in parties)
    assert any("ООО «Бета»" in value for value in parties)


@pytest.mark.asyncio()
async def test_bulleted_requisite_list_reads_roles_bank_and_account() -> None:
    """A «Название: значение» list is one field per line, role-agnostic."""
    pytest.importorskip("docx")
    text = await _parse(_listed_requisites())

    parties = _values(text, "parties")
    assert any("ООО «Альфа»" in value for value in parties)
    assert any("ООО «Бета»" in value for value in parties)

    bank = " | ".join(_values(text, "bank"))
    assert "BY13UNBS00000000000000000407" in bank
    assert "UNBSBY2X" in bank


@pytest.mark.asyncio()
async def test_header_and_footer_requisites_keep_their_source_label() -> None:
    """Number/date in a footer and a party in a header are requisites, not page noise."""
    pytest.importorskip("docx")
    text = await _parse(_header_requisites())

    assert "Верхний колонтитул: Заказчик: ООО «Альфа»" in text
    assert "Нижний колонтитул: Счёт № 113 от 26.02.2026" in text
    assert any("ООО «Альфа»" in value for value in _values(text, "parties"))
    assert any("113" in value for value in _values(text, "number_date"))
    assert any("26.02.2026" in value for value in _values(text, "number_date"))
