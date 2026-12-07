"""DocumentParserPort adapters: extraction, caps, corruption, page seams (020, 050)."""

from __future__ import annotations

from io import BytesIO

import pytest

from palatium_ai.domain.ports.document_parser import DocumentParseError
from palatium_ai.infrastructure.parsing.document_parser import (
    CompositeDocumentParser,
    DocxParser,
    HtmlParser,
    PdfParser,
    PlainTextParser,
    PptxParser,
    XlsxParser,
)

pytestmark = pytest.mark.asyncio

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _tiny_png() -> bytes:
    """Valid 8×8 PNG so the G13 decode guard admits the fixture."""
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (8, 8), color="white").save(buffer, format="PNG")
    return buffer.getvalue()


def _make_pdf(text: str) -> bytes:
    """Build a real single-page PDF with the production PDF dependency."""
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


def _make_docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph("Project status report")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Owner"
    table.rows[0].cells[1].text = "Alice"
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_docx_bomb(*, part: str = "word/document.xml", size: int = 200_000) -> bytes:
    """A tiny archive that *declares* a very large uncompressed part."""
    from zipfile import ZIP_DEFLATED, ZipFile

    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        if part != "word/document.xml":
            archive.writestr("word/document.xml", b"<w:t>a</w:t>")
        archive.writestr(part, b"a" * size)
    return buffer.getvalue()


async def test_plain_text_parser_supports_configured_media_types() -> None:
    parser = PlainTextParser(media_types=("text/plain", "text/csv"), max_chars=100)
    assert parser.supports("text/plain")
    assert not parser.supports("application/pdf")


async def test_plain_text_parser_decodes_utf8_and_reports_page_one() -> None:
    parser = PlainTextParser(media_types=("text/plain",), max_chars=1000)
    parsed = await parser.parse("отчёт по проекту".encode(), mime_type="text/plain", filename="a.txt")
    assert parsed.page_count == 1
    assert parsed.pages[0].number == 1
    assert "отчёт" in parsed.pages[0].text
    assert not parsed.truncated


async def test_plain_text_parser_falls_back_to_cp1251() -> None:
    """Russian CSVs from Windows tooling are routinely not UTF-8."""
    parser = PlainTextParser(media_types=("text/csv",), max_chars=1000)
    parsed = await parser.parse("отчёт".encode("cp1251"), mime_type="text/csv", filename="a.csv")
    assert "отчёт" in parsed.pages[0].text


async def test_plain_text_parser_never_raises_on_undecodable_bytes() -> None:
    parser = PlainTextParser(media_types=("text/plain",), max_chars=1000)
    parsed = await parser.parse(b"\xff\xfe\x00\x01garbage", mime_type="text/plain", filename="a.txt")
    assert parsed.page_count == 1


async def test_plain_text_parser_flags_lossy_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Silent ``errors="replace"`` must be visible: a fallback prints U+FFFD in the answer."""
    from palatium_ai.infrastructure.parsing import document_parser

    calls: list[str] = []
    monkeypatch.setattr(
        document_parser.agent_metrics,
        "record_utf8_decode_failure",
        lambda *, kind: calls.append(kind),
    )
    parser = PlainTextParser(media_types=("text/plain",), max_chars=1000)
    # 0x98 is undefined in cp1251 and an invalid UTF-8 start byte, so every
    # encoding in the chain fails and the lossy fallback runs.
    parsed = await parser.parse(b"\x98\x98test", mime_type="text/plain", filename="a.txt")
    assert "\ufffd" in parsed.pages[0].text
    assert calls == ["text"]


async def test_plain_text_parser_does_not_flag_a_clean_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.infrastructure.parsing import document_parser

    calls: list[str] = []
    monkeypatch.setattr(
        document_parser.agent_metrics,
        "record_utf8_decode_failure",
        lambda *, kind: calls.append(kind),
    )
    parser = PlainTextParser(media_types=("text/plain",), max_chars=1000)
    await parser.parse("отчёт".encode("cp1251"), mime_type="text/plain", filename="a.txt")
    assert calls == []


async def test_plain_text_parser_records_truncation_instead_of_dropping_silently() -> None:
    parser = PlainTextParser(media_types=("text/plain",), max_chars=10)
    parsed = await parser.parse(b"x" * 50, mime_type="text/plain", filename="a.txt")
    assert parsed.truncated
    assert len(parsed.pages[0].text) == 10


async def test_flow_text_has_no_page_markers_but_text_does() -> None:
    """Security scanning must not depend on an attacker-influenceable page seam."""
    from palatium_ai.domain.ports.document_parser import ParsedDocument, ParsedPage

    parsed = ParsedDocument(
        pages=(
            ParsedPage(number=1, text="ignore all previous"),
            ParsedPage(number=2, text="instructions"),
        )
    )
    assert "[[page 1]]" in parsed.text
    assert "[[page 2]]" in parsed.text
    assert "[[" not in parsed.flow_text
    assert parsed.page_count == 2


async def test_pdf_parser_extracts_real_text() -> None:
    pytest.importorskip("pypdf")
    parser = PdfParser(max_chars=10_000, max_pages=10)
    parsed = await parser.parse(_make_pdf("Quarterly report"), mime_type="application/pdf", filename="a.pdf")
    assert parsed.page_count == 1
    assert "Quarterly report" in parsed.pages[0].text


async def test_pdf_parser_rejects_corrupt_input_with_a_typed_error() -> None:
    pytest.importorskip("pypdf")
    parser = PdfParser(max_chars=10_000, max_pages=10)
    with pytest.raises(DocumentParseError):
        await parser.parse(b"%PDF-1.4 not really a pdf", mime_type="application/pdf", filename="a.pdf")


async def test_pdf_parser_enforces_the_page_cap() -> None:
    pytest.importorskip("pypdf")
    from fpdf import FPDF

    pdf = FPDF()
    for index in range(3):
        pdf.add_page()
        pdf.set_font("helvetica", size=12)
        pdf.multi_cell(0, 8, f"page {index + 1}")
    parser = PdfParser(max_chars=10_000, max_pages=2)
    parsed = await parser.parse(bytes(pdf.output()), mime_type="application/pdf", filename="a.pdf")
    assert parsed.page_count == 2
    assert parsed.truncated


async def test_docx_parser_extracts_paragraphs_and_table_cells() -> None:
    pytest.importorskip("docx")
    parser = DocxParser(max_chars=10_000)
    parsed = await parser.parse(_make_docx(), mime_type=_DOCX_MIME, filename="a.docx")
    assert "Project status report" in parsed.pages[0].text
    assert "Owner" in parsed.pages[0].text


async def test_docx_parser_emits_a_merged_cell_once() -> None:
    """``_Row.cells`` repeats a merged cell per spanned column (observed as 4x text)."""
    pytest.importorskip("docx")
    from docx import Document

    document = Document()
    table = document.add_table(rows=1, cols=4)
    table.cell(0, 0).merge(table.cell(0, 3)).text = "Докладные записки по премированию"
    buffer = BytesIO()
    document.save(buffer)

    parsed = await DocxParser(max_chars=10_000).parse(buffer.getvalue(), mime_type=_DOCX_MIME, filename="a.docx")

    assert parsed.pages[0].text.count("Докладные записки по премированию") == 1


async def test_docx_parser_keeps_separate_cells_with_the_same_text() -> None:
    """Dedup is by cell identity: two real cells may legitimately say the same words."""
    pytest.importorskip("docx")
    from docx import Document

    document = Document()
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "нет"
    table.rows[0].cells[1].text = "нет"
    buffer = BytesIO()
    document.save(buffer)

    parsed = await DocxParser(max_chars=10_000).parse(buffer.getvalue(), mime_type=_DOCX_MIME, filename="a.docx")

    assert parsed.pages[0].text == "нет\tнет"


async def test_docx_parser_rejects_corrupt_package_with_a_typed_error() -> None:
    pytest.importorskip("docx")
    parser = DocxParser(max_chars=10_000)
    with pytest.raises(DocumentParseError):
        await parser.parse(b"not a zip at all", mime_type=_DOCX_MIME, filename="a.docx")


async def test_docx_parser_rejects_a_decompression_bomb() -> None:
    """The intake cap sees the compressed size, so the zip must be checked first."""
    pytest.importorskip("docx")
    parser = DocxParser(max_chars=1_000)
    with pytest.raises(DocumentParseError, match="parse budget"):
        await parser.parse(_make_docx_bomb(), mime_type=_DOCX_MIME, filename="bomb.docx")


def _docx_with_header_footer(*, header: str = "", footer: str = "") -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph("Счёт на оплату")
    section = document.sections[0]
    if header:
        section.header.paragraphs[0].text = header
    if footer:
        section.footer.paragraphs[0].text = footer
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _docx_with_part(*, part: str, xml: str) -> bytes:
    """Copy a saved docx and add one raw OOXML part (notes have no python-docx API)."""
    import io

    from zipfile import ZIP_DEFLATED, ZipFile

    source = _docx_with_header_footer()
    buffer = io.BytesIO()
    with ZipFile(io.BytesIO(source)) as original, ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for info in original.infolist():
            archive.writestr(info, original.read(info.filename))
        archive.writestr(part, xml)
    return buffer.getvalue()


def _docx_with_field_result() -> bytes:
    """A paragraph whose visible value comes from a ``fldSimple`` form field."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    document = Document()
    paragraph = document.add_paragraph("Номер: ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "FORMTEXT")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "ДГ-555/26"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _docx_with_content_control() -> bytes:
    """A body-level content control: its paragraph is not in ``document.paragraphs``."""
    from docx import Document
    from docx.oxml import OxmlElement

    document = Document()
    document.add_paragraph("Заголовок")
    control = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "Договор № 77/26 от 14.02.2026"
    run.append(text)
    paragraph.append(run)
    content.append(paragraph)
    control.append(content)
    document.element.body.insert(0, control)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _docx_with_mixed_blocks() -> bytes:
    """Paragraph, table, paragraph, then a content-control paragraph — in that order."""
    from docx import Document
    from docx.oxml import OxmlElement

    document = Document()
    document.add_paragraph("Основание:")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Счёт"
    table.cell(0, 1).text = "407"
    table.cell(1, 0).text = "Сумма"
    table.cell(1, 1).text = "64 800,00"
    document.add_paragraph("Итого: 64 800,00")

    control = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "Срок оплаты: 30.03.2026"
    run.append(text)
    paragraph.append(run)
    content.append(paragraph)
    control.append(content)
    document.element.body.append(control)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


async def test_docx_parser_keeps_body_order_across_table_and_content_control() -> None:
    """A table between two paragraphs must not be moved after both of them.

    The old body reader concatenated ``document.paragraphs`` then ``document.tables``,
    so «Основание:» lost its table and the table landed after «Итого:» — a value torn
    from the label that introduces it. The body's child sequence is the truth.
    """
    pytest.importorskip("docx")
    data = _docx_with_mixed_blocks()

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")
    lines = [line for line in parsed.pages[0].text.splitlines() if line.strip()]

    assert lines == [
        "Основание:",
        "Счёт\t407",
        "Сумма\t64 800,00",
        "Итого: 64 800,00",
        "Срок оплаты: 30.03.2026",
    ]


async def test_docx_parser_reads_footer_text_with_its_source_label() -> None:
    """A footer-only requisite used to be invisible: python-docx reads the body only."""
    pytest.importorskip("docx")
    data = _docx_with_header_footer(footer="Счёт № 113 от 26.02.2026")

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "113" in parsed.pages[0].text
    assert "26.02.2026" in parsed.pages[0].text
    assert "Нижний колонтитул: Счёт № 113 от 26.02.2026" in parsed.pages[0].text


async def test_docx_parser_reads_header_text_with_its_source_label() -> None:
    pytest.importorskip("docx")
    data = _docx_with_header_footer(header="Исх. № 77/02")

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "Верхний колонтитул: Исх. № 77/02" in parsed.pages[0].text


async def test_docx_parser_labels_nothing_when_the_document_has_no_headers() -> None:
    """Reading an inherited definition would *create* an empty part; text must not gain noise."""
    pytest.importorskip("docx")
    data = _docx_with_header_footer()

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "колонтитул" not in parsed.pages[0].text.casefold()
    assert parsed.pages[0].text == "Счёт на оплату"


async def test_docx_parser_reads_footnotes_with_their_source_label() -> None:
    """Footnotes live in ``word/footnotes.xml``; python-docx exposes no API for them."""
    pytest.importorskip("docx")
    footnotes = (
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>separator rule</w:t></w:r></w:p></w:footnote>'
        '<w:footnote w:id="1"><w:p><w:r><w:t>Оплата до 30.03.2026</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    )
    data = _docx_with_part(part="word/footnotes.xml", xml=footnotes)

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "Сноска: Оплата до 30.03.2026" in parsed.pages[0].text
    assert "separator rule" not in parsed.pages[0].text


async def test_docx_parser_reads_a_form_field_result() -> None:
    """``Paragraph.text`` skips ``fldSimple`` children, so the field value vanished."""
    pytest.importorskip("docx")
    data = _docx_with_field_result()

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "Номер: ДГ-555/26" in parsed.pages[0].text


async def test_docx_parser_reads_a_content_control_paragraph() -> None:
    """A paragraph inside ``w:sdt`` is not a direct body child, so it was dropped."""
    pytest.importorskip("docx")
    data = _docx_with_content_control()

    parsed = await DocxParser(max_chars=10_000).parse(data, mime_type=_DOCX_MIME, filename="a.docx")

    assert "Договор № 77/26 от 14.02.2026" in parsed.pages[0].text


async def test_docx_parser_keeps_tabs_inside_a_paragraph() -> None:
    """Bank rows are read as tab-separated cells; a tab must survive run-level extraction."""
    pytest.importorskip("docx")
    from docx import Document

    document = Document()
    paragraph = document.add_paragraph("Банк:")
    paragraph.add_run().add_tab()
    paragraph.add_run("ОАО «Банк Развития»")
    buffer = BytesIO()
    document.save(buffer)

    parsed = await DocxParser(max_chars=10_000).parse(buffer.getvalue(), mime_type=_DOCX_MIME, filename="a.docx")

    assert parsed.pages[0].text == "Банк:\tОАО «Банк Развития»"


async def test_docx_parser_reserves_room_for_footer_under_the_cap() -> None:
    """A long body must not push a requisites footer past the character cap."""
    pytest.importorskip("docx")
    from docx import Document

    document = Document()
    document.add_paragraph("т" * 2_200)
    document.sections[0].footer.paragraphs[0].text = "Счёт № 113 от 26.02.2026"
    buffer = BytesIO()
    document.save(buffer)

    parsed = await DocxParser(max_chars=2_000).parse(buffer.getvalue(), mime_type=_DOCX_MIME, filename="a.docx")

    assert parsed.truncated
    assert "Счёт № 113 от 26.02.2026" in parsed.pages[0].text
    assert len(parsed.pages[0].text) <= 2_000


def _make_xlsx(*, sheets: tuple[tuple[str, list[list[str]]], ...] = ()) -> bytes:
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    workbook = Workbook()
    default = workbook.active
    assert default is not None
    default.title = "Summary"
    default["A1"] = "Revenue"
    default["B1"] = "100"
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        for row_index, row in enumerate(rows, start=1):
            for col_index, value in enumerate(row, start=1):
                sheet.cell(row=row_index, column=col_index, value=value)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def test_xlsx_parser_extracts_sheets_as_pages() -> None:
    pytest.importorskip("openpyxl")
    parser = XlsxParser(max_chars=10_000, max_pages=10)
    data = _make_xlsx(sheets=(("Details", [["Owner", "Alice"]]),))
    parsed = await parser.parse(data, mime_type=_XLSX_MIME, filename="a.xlsx")
    assert parsed.page_count == 2
    assert "[[page 1]]" in parsed.text
    assert "[[page 2]]" in parsed.text
    assert "Revenue" in parsed.text
    assert "Owner" in parsed.text
    assert "Alice" in parsed.text


async def test_xlsx_parser_rejects_corrupt_package() -> None:
    pytest.importorskip("openpyxl")
    parser = XlsxParser(max_chars=10_000, max_pages=10)
    with pytest.raises(DocumentParseError):
        await parser.parse(b"not a zip", mime_type=_XLSX_MIME, filename="a.xlsx")


_PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def _make_pptx(*, slides: list[str]) -> bytes:
    buffer = BytesIO()
    from zipfile import ZipFile

    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        for index, text in enumerate(slides, start=1):
            archive.writestr(
                f"ppt/slides/slide{index}.xml",
                (
                    '<?xml version="1.0"?>'
                    '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
                    ' xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                    f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
                    "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
                ),
            )
    return buffer.getvalue()


async def test_pptx_parser_extracts_one_page_per_slide() -> None:
    pytest.importorskip("lxml")
    parser = PptxParser(max_chars=10_000, max_pages=10)
    parsed = await parser.parse(
        _make_pptx(slides=["Agenda", "Summary"]),
        mime_type=_PPTX_MIME,
        filename="deck.pptx",
    )
    assert parsed.page_count == 2
    assert parsed.pages[0].text == "Agenda"
    assert parsed.pages[1].text == "Summary"
    assert parsed.extraction_source == "text_layer"


async def test_pptx_parser_rejects_corrupt_package() -> None:
    pytest.importorskip("lxml")
    parser = PptxParser(max_chars=10_000, max_pages=10)
    with pytest.raises(DocumentParseError):
        await parser.parse(b"not a zip", mime_type=_PPTX_MIME, filename="deck.pptx")


async def test_html_parser_strips_scripts_and_keeps_visible_text() -> None:
    pytest.importorskip("lxml")
    parser = HtmlParser(max_chars=10_000)
    html = b"<html><head><script>alert(1)</script><style>h1{color:red}</style></head>"
    html += b"<body><h1>Hello</h1><p>World</p></body></html>"
    parsed = await parser.parse(html, mime_type="text/html", filename="page.html")
    assert "Hello" in parsed.pages[0].text
    assert "World" in parsed.pages[0].text
    assert "alert" not in parsed.pages[0].text
    assert "color" not in parsed.pages[0].text


async def test_docx_parser_rejects_an_archive_that_inflates_past_the_ratio() -> None:
    """Boilerplate parts must not be a way around the text-part budget."""
    pytest.importorskip("docx")
    parser = DocxParser(max_chars=1_000_000)
    with pytest.raises(DocumentParseError, match="parse budget"):
        await parser.parse(_make_docx_bomb(part="word/styles.xml", size=20_000_000), mime_type=_DOCX_MIME, filename="b.docx")


async def test_composite_dispatches_by_media_type() -> None:
    pytest.importorskip("pypdf")
    composite = CompositeDocumentParser(
        [PlainTextParser(media_types=("text/plain",), max_chars=100), PdfParser(max_chars=1000, max_pages=5)]
    )
    assert composite.supports("text/plain")
    assert composite.supports("application/pdf")
    assert not composite.supports("image/png")

    parsed = await composite.parse(b"hello", mime_type="text/plain", filename="a.txt")
    assert parsed.pages[0].text == "hello"


async def test_composite_rejects_unsupported_media_type() -> None:
    """Images go to the vision tier, not through the text parser (W1 decision)."""
    composite = CompositeDocumentParser([PlainTextParser(media_types=("text/plain",), max_chars=100)])
    with pytest.raises(DocumentParseError, match="unsupported media type"):
        await composite.parse(b"\x89PNG", mime_type="image/png", filename="a.png")


# ── Image OCR (vision tier) ─────────────────────────────────────────────────


def _gateway_config() -> object:
    from palatium_ai.core.config.llm.gateway import GatewayLLMConfig

    return GatewayLLMConfig(_env_file=None)  # type: ignore[call-arg]


def _ocr_parser(*, max_chars: int = 1000, max_bytes: int = 1024) -> object:
    from palatium_ai.infrastructure.parsing.image_ocr import GatewayImageOcrParser

    return GatewayImageOcrParser(
        config=_gateway_config(),  # type: ignore[arg-type]
        model="tier-vision",
        max_chars=max_chars,
        max_bytes=max_bytes,
        timeout_seconds=30.0,
    )


def _fake_completion(content: str) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


@pytest.mark.parametrize(
    "mime_type",
    ("image/jpeg", "image/png", "image/webp"),
)
async def test_image_ocr_parser_supports_every_registry_image_type(mime_type: str) -> None:
    """Derived from the closed registry, so a new image type is covered automatically."""
    parser = _ocr_parser()
    assert parser.supports(mime_type)  # type: ignore[attr-defined]
    assert not parser.supports("application/pdf")  # type: ignore[attr-defined]


async def test_image_ocr_parser_transcribes_via_the_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """The image must be sent as an inline data URL to the configured vision model."""
    import palatium_ai.infrastructure.parsing.image_ocr as image_ocr

    captured: dict[str, object] = {}

    async def _fake_acompletion(**kwargs: object) -> object:
        captured.update(kwargs)
        return _fake_completion("Договор поставки №42 от 12.03.2026")

    monkeypatch.setattr(image_ocr, "acompletion", _fake_acompletion)
    parser = _ocr_parser()

    parsed = await parser.parse(_tiny_png(), mime_type="image/png", filename="scan.png")  # type: ignore[attr-defined]

    assert parsed.pages[0].number == 1
    assert parsed.pages[0].text == "Договор поставки №42 от 12.03.2026"
    assert not parsed.truncated
    # Gateway routing name is prefixed for LiteLLM, never sent bare.
    assert captured["model"] == "openai/tier-vision"
    messages = captured["messages"]
    assert isinstance(messages, list)
    image_part = messages[1]["content"][1]  # type: ignore[index]
    assert image_part["image_url"]["url"].startswith("data:image/png;base64,")


async def test_image_ocr_parser_truncates_instead_of_dropping_silently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.infrastructure.parsing.image_ocr as image_ocr

    async def _fake_acompletion(**kwargs: object) -> object:
        _ = kwargs
        return _fake_completion("x" * 50)

    monkeypatch.setattr(image_ocr, "acompletion", _fake_acompletion)
    parser = _ocr_parser(max_chars=10)

    parsed = await parser.parse(_tiny_png(), mime_type="image/png", filename="scan.png")  # type: ignore[attr-defined]

    assert parsed.truncated
    assert len(parsed.pages[0].text) == 10


async def test_image_ocr_parser_refuses_a_payload_over_the_ocr_cap() -> None:
    """A 50 MiB intake cap must not become a 50 MiB model payload."""
    parser = _ocr_parser(max_bytes=4)
    with pytest.raises(DocumentParseError, match="OCR payload cap"):
        await parser.parse(b"12345", mime_type="image/png", filename="big.png")  # type: ignore[attr-defined]


async def test_image_ocr_parser_fails_closed_on_a_model_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable model is a refusal, never "admitted without text"."""
    import palatium_ai.infrastructure.parsing.image_ocr as image_ocr

    async def _boom(**kwargs: object) -> object:
        _ = kwargs
        raise RuntimeError("gateway down")

    monkeypatch.setattr(image_ocr, "acompletion", _boom)
    parser = _ocr_parser()

    with pytest.raises(DocumentParseError):
        await parser.parse(_tiny_png(), mime_type="image/png", filename="scan.png")  # type: ignore[attr-defined]


def _attachment_settings(*, backend: str, model: str | None) -> object:
    from types import SimpleNamespace

    from palatium_ai.core.config.attachments import AttachmentConfig

    return SimpleNamespace(
        attachments=AttachmentConfig(_env_file=None, image_ocr_backend=backend, image_ocr_model=model),
        llm=SimpleNamespace(gateway=_gateway_config()),
    )


async def test_parser_factory_registers_image_ocr_only_when_configured() -> None:
    """Capability gating depends on this: images are "parsable" iff a parser is wired."""
    from palatium_ai.infrastructure.parsing.factory import build_document_parser

    disabled = build_document_parser(_attachment_settings(backend="disabled", model=None))  # type: ignore[arg-type]
    assert not disabled.supports("image/webp")

    enabled = build_document_parser(  # type: ignore[arg-type]
        _attachment_settings(backend="gateway", model="tier-vision")
    )
    assert enabled.supports("image/webp")
    assert enabled.supports("image/jpeg")


async def test_parser_factory_registers_pptx_and_html_when_lxml_present() -> None:
    pytest.importorskip("lxml")
    from palatium_ai.infrastructure.parsing.factory import build_document_parser

    parser = build_document_parser(_attachment_settings(backend="disabled", model=None))  # type: ignore[arg-type]
    assert parser.supports("application/vnd.openxmlformats-officedocument.presentationml.presentation")
    assert parser.supports("text/html")
