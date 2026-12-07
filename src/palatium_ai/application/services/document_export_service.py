# src/palatium_ai/application/services/document_export_service.py

"""Application facade for document export (presentation must not import infrastructure)."""

from __future__ import annotations

from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.ports.content_export import ContentDocumentExporterPort


class ExportFormatUnavailableError(RuntimeError):
    """The requested format has no exporter wired (fail-closed, never a silent PDF)."""


class DocumentExportService:
    """Render ContentDocument artifacts for download."""

    def __init__(
        self,
        exporter: ContentDocumentExporterPort,
        docx_exporter: ContentDocumentExporterPort | None = None,
        xlsx_exporter: ContentDocumentExporterPort | None = None,
    ) -> None:
        self._exporter = exporter
        self._docx_exporter = docx_exporter
        self._xlsx_exporter = xlsx_exporter

    def export_pdf(self, document: ContentDocument) -> bytes:
        """Serialize a typed document to PDF bytes."""
        return self._exporter.export(document)

    def export_docx(self, document: ContentDocument) -> bytes:
        """Serialize the *same* typed document to DOCX bytes (ADR-0018 parity).

        Missing exporter raises instead of serving another format: a download named
        ``.docx`` that contains PDF bytes is a corrupt artifact, not a degradation.
        """
        if self._docx_exporter is None:
            raise ExportFormatUnavailableError("docx export is not configured")
        return self._docx_exporter.export(document)

    def export_xlsx(self, document: ContentDocument) -> bytes:
        """Serialize the *same* typed document to XLSX bytes (ADR-0041).

        No exporter means 503 for the caller: a ``.xlsx`` download filled with
        another format's bytes would be a corrupt artifact, not a degradation.
        """
        if self._xlsx_exporter is None:
            raise ExportFormatUnavailableError("xlsx export is not configured")
        return self._xlsx_exporter.export(document)
