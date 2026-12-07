# src/palatium_ai/domain/attachments/preview.py

"""Read-only preview projection of a stored attachment (DOCX/XLSX/CSV/MD/TXT).

The preview is a *projection*, not a second document format: it reuses the answer
block union (``ContentBlock``) so the rail paints a Word/Excel file with the same
renderer the answer body uses. Nothing here is persisted and no field asserts a
fact about the file that the bytes do not carry — omitted parts are reported as
machine codes in :attr:`PreviewDocument.notes`, and the UI names them.

Why not ``ContentDocument``: a preview has no answer semantics (locale, actions,
confidence, review state). Reusing it would force the server to invent a
confidence for a file it merely opened, and the client would have to ignore those
fields anyway.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from palatium_ai.domain.content.content_document import ContentBlock, validate_content_block

#: What the rail should assume when it lays the projection out. ``sheet`` is not a
#: different payload — it records that the source was a workbook so the pane can
#: keep its own chrome (e.g. no page zoom).
PreviewKind = Literal["document", "sheet", "text"]

#: Reasons a projection is incomplete. Closed set: an unmapped code would be a
#: silent omission, and the UI maps each code to a line the user can read.
PreviewNote = Literal[
    "images_omitted",
    "rows_truncated",
    "columns_truncated",
    "cells_truncated",
    "sheets_truncated",
    "blocks_truncated",
    "text_truncated",
]


class PreviewProjectionError(RuntimeError):
    """Adapter could not read the stored bytes (corrupt, encrypted, unsupported).

    Kept next to the contract: the port promises "blocks or this error", and the
    use-case maps it to :class:`~palatium_ai.domain.attachments.errors.AttachmentPreviewFailedError`
    without inspecting a driver exception type.
    """


class PreviewDocument(BaseModel):
    """One attachment rendered as typed blocks for the preview rail."""

    model_config = {"frozen": True}

    schema_version: Literal[1] = 1
    kind: PreviewKind
    #: Sheet/section titles are blocks, so this stays the document's own title.
    title: str | None = Field(default=None, max_length=300)
    #: Empty is a legitimate state (an empty sheet/file) — the rail shows its own
    #: "nothing to show" line instead of a fabricated paragraph.
    blocks: tuple[ContentBlock, ...] = Field(default_factory=tuple)
    notes: tuple[PreviewNote, ...] = ()

    @model_validator(mode="after")
    def _blocks_hold_their_shape(self) -> PreviewDocument:
        """A projector builds blocks directly, so it must pass the same rules."""
        for block in self.blocks:
            validate_content_block(block)
        return self


__all__ = ["PreviewDocument", "PreviewKind", "PreviewNote", "PreviewProjectionError"]
