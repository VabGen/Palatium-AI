from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto


class TypicalSummaryDto(EdmsBaseDto):
    id: UUID | None = None
    summary_text: str | None = Field(None, max_length=255)
    active: bool | None = None
    create_date: datetime | None = None


class TypicalSummaryTaskDto(EdmsBaseDto):
    id: UUID | None = None
    summary_task_text: str | None = None
    active: bool | None = None
    create_date: datetime | None = None


class TypicalControlPointDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    create_date: datetime | None = None
