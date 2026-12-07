# src/palatium_ai/domain/ports/document_preview.py

"""Port for projecting stored attachment bytes into preview blocks.

Mirrors :class:`palatium_ai.domain.ports.document_parser.DocumentParserPort`: the
adapter owns third-party libraries and runs them off the event loop, the use-case
owns ownership checks and audit. A media type the adapter cannot project is
reported by ``supports`` before any bytes are read.
"""

from __future__ import annotations

from typing import Protocol

from palatium_ai.domain.attachments.preview import PreviewDocument


class DocumentPreviewPort(Protocol):
    """Owner of the format → blocks projection."""

    def supports(self, mime_type: str) -> bool:
        """Whether this adapter can project the media type at all."""
        ...

    async def preview(self, data: bytes, *, mime_type: str, filename: str) -> PreviewDocument:
        """Project original bytes into blocks.

        Raises :class:`palatium_ai.domain.attachments.preview.PreviewProjectionError`
        when the bytes cannot be read; never returns a half-rendered document in
        place of a failure.
        """
        ...


__all__ = ["DocumentPreviewPort"]
