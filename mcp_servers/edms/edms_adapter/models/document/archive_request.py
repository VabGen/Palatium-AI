# mcp_servers/edms/edms_adapter/models/document/archive_request.py

"""Archive write body — ``PUT api/document/{id}/archive``."""

from __future__ import annotations

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto


class DocumentArchiveRequest(WireDto):
    """``controller.request.DocumentArchiveRequest`` — only ``inArchive``."""

    in_archive: bool = Field(validation_alias="inArchive")
