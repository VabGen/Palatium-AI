# mcp_servers/edms/edms_adapter/models/document/hit.py

"""Document list/search hit — element of ``SliceDto.content`` (DocumentDto / DocumentShort)."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto


class DocumentHit(WireDto):
    """One document in full-search / ``findAllShort`` content.

    OpenSearch hit ``_score`` is **not** mapped onto ``DocumentDto`` in
    ``OpenSearchDto.convert`` — do not invent ``score`` on this wire model.
    """

    id: UUID | str
    short_summary: str | None = Field(default=None, validation_alias="shortSummary")
    reg_number: str | None = Field(default=None, validation_alias="regNumber")
    status: str | None = None
    doc_category_constant: str | None = Field(
        default=None,
        validation_alias="docCategoryConstant",
    )


DocumentHitWire = DocumentHit
