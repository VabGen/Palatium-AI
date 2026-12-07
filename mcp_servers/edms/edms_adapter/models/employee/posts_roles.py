from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import RoleType


class PostDto(EdmsBaseDto):
    id: int | None = Field(None, description="Идентификатор должности")
    post_name: str | None = Field(None, description="Наименование должности")
    post_code: str | None = Field(None, description="Код должности")
    create_date: datetime | None = None


class PostRequest(EdmsBaseDto):
    id: int | None = None
    post_name: str | None = None
    post_code: str | None = None


class RoleDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = Field(None, max_length=255, description="Value length should be 255 signs")
    system_name: str | None = None
    system: bool | None = None
    type: RoleType | None = None
    system_manage: bool | None = None
    create_date: datetime | None = None
