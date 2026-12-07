# tests/unit/test_documents_export_router.py

"""Export endpoints register the rendered file as a thread attachment (ADR-0040).

The router is a thin adapter, so three properties are asserted:
1. what reaches ``register_generated`` is exactly the bytes the caller downloaded;
2. a *typed* registration refusal never fails the download;
3. a deployment without attachment wiring still exports.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.application.services.document_export_service import ExportFormatUnavailableError
from palatium_ai.domain.attachments import Attachment
from palatium_ai.domain.attachments.errors import AttachmentIntakeRejectedError
from palatium_ai.presentation.api.routers import documents
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    import pytest

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
_PDF_BYTES = b"%PDF-1.7 exported"
_DOCX_BYTES = b"PK\x03\x04 exported"
_XLSX_BYTES = b"PK\x03\x04 workbook"

_DOCUMENT = {
    "schema_version": 1,
    "locale": "ru-RU",
    "title": "Возражения на заявление",
    "blocks": [{"type": "paragraph", "text": "Ответ", "icon": None}],
    "actions": [],
    "meta": {"confidence": 0.9, "requires_review": False, "source_refs": []},
}


class _FakeExportService:
    def __init__(self) -> None:
        self.pdf_calls = 0
        self.docx_calls = 0
        self.xlsx_calls = 0
        self.xlsx_error: Exception | None = None

    def export_pdf(self, document: object) -> bytes:
        self.pdf_calls += 1
        return _PDF_BYTES

    def export_docx(self, document: object) -> bytes:
        self.docx_calls += 1
        return _DOCX_BYTES

    def export_xlsx(self, document: object) -> bytes:
        self.xlsx_calls += 1
        if self.xlsx_error is not None:
            raise self.xlsx_error
        return _XLSX_BYTES


class _FakeAttachmentService:
    """Records what the export handed over; optionally refuses like the domain does."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def register_generated(self, **kwargs: object) -> Attachment:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return Attachment(
            id=uuid4(),
            user_id=str(kwargs["user_id"]),
            thread_id=str(kwargs["thread_id"]),
            filename=str(kwargs["filename"]),
            mime_type=str(kwargs["mime_type"]),
            size_bytes=len(kwargs["data"]),  # type: ignore[arg-type]
            blob_key="attachments/generated",
            mode="attach",
            origin="generated",
            source_task_id=kwargs.get("source_task_id"),  # type: ignore[arg-type]
            status="ready",
            created_at=_NOW,
        )


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    attachment_service: object | None,
) -> tuple[TestClient, _FakeExportService]:
    app = FastAPI()
    app.include_router(documents.router, prefix="/documents")
    export_service = _FakeExportService()
    resources = SimpleNamespace(
        session_service=AsyncMock(),
        attachment_service=attachment_service,
        document_export_service=export_service,
    )
    monkeypatch.setattr(documents, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        documents,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
    )
    monkeypatch.setattr(documents, "load_session_for_principal", AsyncMock())
    return TestClient(app), export_service


def _body(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {"thread_id": "thread-1", "document": _DOCUMENT}
    payload.update(overrides)
    return payload


def test_pdf_export_registers_the_exact_downloaded_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _FakeAttachmentService()
    client, _ = _client(monkeypatch, attachment_service=service)

    response = client.post("/documents/export/pdf", json=_body(task_id="fmt-7"))

    assert response.status_code == 200
    assert response.content == _PDF_BYTES
    assert len(service.calls) == 1
    call = service.calls[0]
    assert call["user_id"] == "user-1"
    assert call["thread_id"] == "thread-1"
    assert call["mime_type"] == "application/pdf"
    assert call["data"] == _PDF_BYTES
    assert call["source_task_id"] == "fmt-7"
    assert str(call["filename"]).endswith(".pdf")


def test_docx_export_registers_with_the_docx_media_type(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _FakeAttachmentService()
    client, _ = _client(monkeypatch, attachment_service=service)

    response = client.post("/documents/export/docx", json=_body())

    assert response.status_code == 200
    call = service.calls[0]
    assert call["mime_type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert str(call["filename"]).endswith(".docx")
    # No task id on the wire → no invented one; dedupe simply cannot bind it.
    assert call["source_task_id"] is None


def test_registration_refusal_does_not_fail_the_download(monkeypatch: pytest.MonkeyPatch) -> None:
    """The file is the product; a bookkeeping refusal must not turn it into a 5xx."""
    service = _FakeAttachmentService(error=AttachmentIntakeRejectedError("size_exceeded", filename="x.pdf"))
    client, _ = _client(monkeypatch, attachment_service=service)

    response = client.post("/documents/export/pdf", json=_body())

    assert response.status_code == 200
    assert response.content == _PDF_BYTES


def test_export_still_works_without_attachment_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lean install: no attachment service, so nothing to register — not an error."""
    client, export_service = _client(monkeypatch, attachment_service=None)

    response = client.post("/documents/export/pdf", json=_body())

    assert response.status_code == 200
    assert export_service.pdf_calls == 1


def test_export_rejects_an_oversized_task_id(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _FakeAttachmentService()
    client, export_service = _client(monkeypatch, attachment_service=service)

    response = client.post("/documents/export/pdf", json=_body(task_id="x" * 129))

    assert response.status_code == 422
    assert export_service.pdf_calls == 0
    assert service.calls == []


def test_xlsx_export_registers_with_the_spreadsheet_media_type(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _FakeAttachmentService()
    client, _ = _client(monkeypatch, attachment_service=service)

    response = client.post("/documents/export/xlsx", json=_body(task_id="fmt-9"))

    assert response.status_code == 200
    assert response.content == _XLSX_BYTES
    assert response.headers["content-type"] == ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    call = service.calls[0]
    assert call["mime_type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert call["data"] == _XLSX_BYTES
    assert str(call["filename"]).endswith(".xlsx")
    assert call["source_task_id"] == "fmt-9"


def test_xlsx_export_is_503_when_the_exporter_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail-closed: no exporter must not serve bytes of another format under ``.xlsx``."""
    client, export_service = _client(monkeypatch, attachment_service=None)
    export_service.xlsx_error = ExportFormatUnavailableError("xlsx export is not configured")

    response = client.post("/documents/export/xlsx", json=_body())

    assert response.status_code == 503
    assert export_service.xlsx_calls == 1
