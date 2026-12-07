# tests/unit/test_document_preview.py

"""Preview projection: DOCX/XLSX/CSV/MD → typed blocks (rail parity, no renderer).

These tests pin the *contract* the rail consumes: block order, list style, table
shape, and the machine codes that admit an incomplete projection. They do not pin
python-docx/openpyxl internals — a library upgrade may change formatting, not the
`PreviewDocument` shape.
"""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID

import pytest

from docx import Document
from openpyxl import Workbook
from PIL import Image

from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.domain.attachments.errors import (
    AttachmentNotFoundError,
    AttachmentNotUsableError,
    AttachmentPreviewFailedError,
    AttachmentPreviewUnsupportedError,
)
from palatium_ai.domain.attachments.models import Attachment
from palatium_ai.domain.attachments.preview import PreviewDocument, PreviewProjectionError
from palatium_ai.domain.content.content_document import (
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.infrastructure.preview import DocumentPreviewProjector
from palatium_ai.infrastructure.preview.docx_preview import project_docx
from palatium_ai.infrastructure.preview.text_preview import project_text
from palatium_ai.infrastructure.preview.xlsx_preview import project_xlsx

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_ATTACHMENT_ID = UUID("11111111-2222-3333-4444-555555555555")
_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _docx_bytes() -> bytes:
    document = Document()
    document.add_heading("Договор поставки", level=1)
    paragraph = document.add_paragraph()
    paragraph.add_run("Сумма: ")
    bold = paragraph.add_run("100 000")
    bold.bold = True
    document.add_paragraph("Первый пункт", style="List Bullet")
    document.add_paragraph("Второй пункт", style="List Bullet")
    document.add_paragraph("Шаг один", style="List Number")
    table = document.add_table(rows=3, cols=2)
    for row_index, (label, value) in enumerate(
        (("Показатель", "Значение"), ("Выручка", "1 200 000"), ("Заказы", "842")),
    ):
        table.cell(row_index, 0).text = label
        table.cell(row_index, 1).text = value
    image = BytesIO()
    Image.new("RGB", (8, 8), "white").save(image, format="PNG")
    document.add_picture(BytesIO(image.getvalue()))
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Данные"
    sheet.append(["Показатель", "Значение"])
    sheet.append(["Выручка", 1200000])
    sheet.append(["Заказы", 842])
    sheet["B5"] = "=B2+B3"
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def test_docx_projects_headings_emphasis_lists_and_tables_in_order() -> None:
    preview = project_docx(_docx_bytes(), filename="contract.docx")

    assert preview.kind == "document"
    assert preview.title is None
    assert preview.notes == ("images_omitted",)

    assert isinstance(preview.blocks[0], HeadingBlock)
    assert preview.blocks[0].level == 1
    assert isinstance(preview.blocks[1], ParagraphBlock)
    assert "**100 000**" in preview.blocks[1].text

    lists = [block for block in preview.blocks if isinstance(block, ListBlock)]
    assert [block.style for block in lists] == ["unordered", "ordered"]
    assert [item.text for item in lists[0].items] == ["Первый пункт", "Второй пункт"]

    tables = [block for block in preview.blocks if isinstance(block, TableBlock)]
    assert len(tables) == 1
    assert tables[0].columns == ("Показатель", "Значение")
    assert tables[0].rows == (("Выручка", "1 200 000"), ("Заказы", "842"))


def test_docx_uses_the_first_body_row_as_table_header() -> None:
    preview = project_docx(_docx_bytes(), filename="contract.docx")

    table = next(block for block in preview.blocks if isinstance(block, TableBlock))
    assert table.rows[0][0] == "Выручка"


def test_xlsx_projects_sheet_heading_table_and_formula_fallback() -> None:
    preview = project_xlsx(_xlsx_bytes(), filename="report.xlsx")

    assert preview.kind == "sheet"
    headings = [block for block in preview.blocks if isinstance(block, HeadingBlock)]
    assert [heading.text for heading in headings] == ["Данные"]

    table = next(block for block in preview.blocks if isinstance(block, TableBlock))
    assert table.columns == ("Показатель", "Значение")
    assert table.rows[0] == ("Выручка", "1200000")
    # No cached value exists in a file openpyxl wrote itself: the formula is shown,
    # not an empty cell that would read as "no data".
    assert table.rows[2] == ("", "=B2+B3")


def test_csv_is_projected_as_a_table_and_survives_cp1251() -> None:
    data = "Показатель;Значение\nВыручка;1 200 000\nЗаказы;842\n".encode("cp1251")

    preview = project_text(data, mime_type="text/csv", filename="data.csv")

    assert preview.kind == "sheet"
    table = next(block for block in preview.blocks if isinstance(block, TableBlock))
    assert table.columns == ("Показатель", "Значение")
    assert table.rows == (("Выручка", "1 200 000"), ("Заказы", "842"))


def test_markdown_is_projected_through_the_deterministic_parser() -> None:
    data = "# Отчёт\n\n- первый пункт\n- второй пункт\n".encode()

    preview = project_text(data, mime_type="text/markdown", filename="report.md")

    assert preview.kind == "text"
    assert isinstance(preview.blocks[0], HeadingBlock)
    assert isinstance(preview.blocks[1], ListBlock)
    assert [item.text for item in preview.blocks[1].items] == ["первый пункт", "второй пункт"]


def test_long_text_reports_truncation_instead_of_silently_cutting() -> None:
    preview = project_text(b"word " * 20_000, mime_type="text/plain", filename="notes.txt")

    assert "text_truncated" in preview.notes
    assert preview.blocks


def test_corrupt_office_files_raise_the_typed_projection_error() -> None:
    with pytest.raises(PreviewProjectionError):
        project_docx(b"not a zip", filename="broken.docx")
    with pytest.raises(PreviewProjectionError):
        project_xlsx(b"not a zip", filename="broken.xlsx")


def test_projector_claims_only_the_formats_it_can_paint() -> None:
    projector = DocumentPreviewProjector()

    assert projector.supports(_DOCX)
    assert projector.supports(_XLSX)
    assert projector.supports("text/plain")
    assert not projector.supports("application/pdf")
    assert not projector.supports("image/png")
    assert not projector.supports("text/html")


@pytest.mark.asyncio()
async def test_projector_dispatch_runs_off_the_loop() -> None:
    projector = DocumentPreviewProjector()

    preview = await projector.preview(_docx_bytes(), mime_type=_DOCX, filename="contract.docx")

    assert isinstance(preview, PreviewDocument)
    assert preview.blocks


def _attachment(*, mime_type: str = _DOCX, status: str = "ready") -> Attachment:
    return Attachment(
        id=_ATTACHMENT_ID,
        user_id="user-1",
        thread_id="thread-1",
        filename="contract.docx",
        mime_type=mime_type,
        size_bytes=1024,
        blob_key=f"attachments/{_ATTACHMENT_ID}",
        mode="attach",
        status=status,  # type: ignore[arg-type]
        created_at=_NOW,
    )


class _Repo:
    def __init__(self, attachment: Attachment) -> None:
        self._attachment = attachment

    async def get(self, attachment_id: UUID, *, user_id: str) -> Attachment | None:
        if attachment_id == self._attachment.id and user_id == self._attachment.user_id:
            return self._attachment
        return None


class _BlobStore:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read_bytes(self, key: str) -> bytes:
        _ = key
        return self._data


class _Projector:
    def supports(self, mime_type: str) -> bool:
        return mime_type == _DOCX

    async def preview(self, data: bytes, *, mime_type: str, filename: str) -> PreviewDocument:
        _ = (data, mime_type, filename)
        return PreviewDocument(kind="document", blocks=(ParagraphBlock(text="ok"),))


def _service(attachment: Attachment, projector: object | None = None) -> AttachmentService:
    return AttachmentService(
        repository=_Repo(attachment),  # type: ignore[arg-type]
        blob_store=_BlobStore(b"bytes"),  # type: ignore[arg-type]
        pipeline=SimpleNamespace(),  # type: ignore[arg-type]
        preview=projector if projector is not None else _Projector(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio()
async def test_service_projects_only_for_the_owner_and_a_usable_row() -> None:
    service = _service(_attachment())

    preview = await service.preview_document(attachment_id=_ATTACHMENT_ID, user_id="user-1")

    assert preview.blocks == (ParagraphBlock(text="ok"),)


@pytest.mark.asyncio()
async def test_service_hides_foreign_attachments_behind_not_found() -> None:
    service = _service(_attachment())

    with pytest.raises(AttachmentNotFoundError):
        await service.preview_document(attachment_id=_ATTACHMENT_ID, user_id="someone-else")


@pytest.mark.asyncio()
async def test_service_refuses_a_row_that_is_not_usable() -> None:
    service = _service(_attachment(status="pending"))

    with pytest.raises(AttachmentNotUsableError):
        await service.preview_document(attachment_id=_ATTACHMENT_ID, user_id="user-1")


@pytest.mark.asyncio()
async def test_service_answers_unsupported_for_pdf_before_reading_the_blob() -> None:
    service = _service(_attachment(mime_type="application/pdf"))

    with pytest.raises(AttachmentPreviewUnsupportedError):
        await service.preview_document(attachment_id=_ATTACHMENT_ID, user_id="user-1")


@pytest.mark.asyncio()
async def test_service_maps_projection_failures_to_the_typed_error() -> None:
    class _Broken:
        def supports(self, mime_type: str) -> bool:
            return True

        async def preview(self, data: bytes, *, mime_type: str, filename: str) -> PreviewDocument:
            _ = (data, mime_type, filename)
            raise PreviewProjectionError("unreadable")

    service = _service(_attachment(), projector=_Broken())

    with pytest.raises(AttachmentPreviewFailedError):
        await service.preview_document(attachment_id=_ATTACHMENT_ID, user_id="user-1")


def test_preview_document_rejects_a_malformed_table() -> None:
    with pytest.raises(ValueError, match="table row length"):
        PreviewDocument(
            kind="sheet",
            blocks=(TableBlock(columns=("a", "b"), rows=(("1",),)),),
        )
