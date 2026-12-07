# src/palatium_ai/infrastructure/preview/document_preview.py

"""Format dispatch for attachment previews (DOCX / XLSX / text / CSV).

Third-party parsers are synchronous and CPU-bound, so every projection runs in a
worker thread — the same rule the attachment parsers follow. The adapter knows
nothing about ownership, storage or HTTP: it receives bytes that the use-case has
already resolved for the authenticated owner.
"""

from __future__ import annotations

import asyncio

from palatium_ai.domain.attachments.preview import PreviewDocument, PreviewProjectionError
from palatium_ai.infrastructure.preview.docx_preview import project_docx
from palatium_ai.infrastructure.preview.text_preview import project_text
from palatium_ai.infrastructure.preview.xlsx_preview import project_xlsx

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_TEXT_MEDIA_TYPES = frozenset({"text/plain", "text/markdown", "text/csv"})


class DocumentPreviewProjector:
    """Projection adapter for the formats the rail can paint without pdf.js."""

    _SUPPORTED = frozenset({_DOCX, _XLSX, *_TEXT_MEDIA_TYPES})

    def supports(self, mime_type: str) -> bool:
        """PDF/images are client-rendered; HTML and PPTX have no projector yet."""
        return mime_type in self._SUPPORTED

    async def preview(self, data: bytes, *, mime_type: str, filename: str) -> PreviewDocument:
        """Dispatch to the format projector in a worker thread."""
        if mime_type == _DOCX:
            return await asyncio.to_thread(project_docx, data, filename=filename)
        if mime_type == _XLSX:
            return await asyncio.to_thread(project_xlsx, data, filename=filename)
        if mime_type in _TEXT_MEDIA_TYPES:
            return await asyncio.to_thread(
                project_text,
                data,
                mime_type=mime_type,
                filename=filename,
            )
        raise PreviewProjectionError(f"no projector for {mime_type!r}")


__all__ = ["DocumentPreviewProjector"]
