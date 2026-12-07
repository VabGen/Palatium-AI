from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.employee.org import EmployeeDto


class AccessGriefDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    short_name: str | None = None
    active: bool | None = None
    create_date: datetime | None = None


class AccessGriefRequest(EdmsBaseDto):
    id: UUID | None = None
    name: str = Field(..., max_length=255)
    short_name: str = Field(..., max_length=255)
    organization_id: str | None = None
    active: bool = True
    employee_add: set[UUID] | None = None
    employee_delete: list[UUID] | None = None


class AccessGriefFilter(EdmsBaseDto):
    search: str | None = Field(None, description="Строка поиска по названию или краткому названию")
    active: bool | None = Field(None, description="Признак активности")


class EmployeeAccessGriefDto(EdmsBaseDto):
    id: UUID | None = None
    employee_id: UUID | None = None
    access_grief_id: UUID | None = None
    organization_id: str | None = None
    employee: EmployeeDto | None = None
    access_grief: AccessGriefDto | None = None
