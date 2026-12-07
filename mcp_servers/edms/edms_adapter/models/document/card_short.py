# mcp_servers/edms/edms_adapter/models/document/card_short.py

"""Document card wire-subset — ``GET api/document/{id}`` → ``DocumentDto``."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto


class DocumentCard(WireDto):
    """Whitelist fields from ``dto.model.DocumentDto`` (no process history / summary).

    Note: ``DocumentDto`` has **no** ``inArchive`` boolean — archive slice is a
    search filter (``docInArchive``), not a card field. Closest card signal is
    ``status == ARCHIVE`` when present.
    """

    id: UUID | str
    reg_number: str | None = Field(default=None, validation_alias="regNumber")
    short_summary: str | None = Field(default=None, validation_alias="shortSummary")
    doc_category_constant: str | None = Field(
        default=None,
        validation_alias="docCategoryConstant",
    )
    # DocumentStatus enum name on wire (str); unknown values must parse.
    status: str | None = None
    create_date: datetime | None = Field(default=None, validation_alias="createDate")
    reg_date: datetime | None = Field(default=None, validation_alias="regDate")
    organization_id: str | None = Field(default=None, validation_alias="organizationId")


DocumentCardWire = DocumentCard
