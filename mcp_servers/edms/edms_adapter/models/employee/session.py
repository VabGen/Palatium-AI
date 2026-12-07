from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import EmployeeIoType
from mcp_servers.edms.edms_adapter.models.reference import CountryDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.employee.org import DepartmentDto, EmployeeDto
    from mcp_servers.edms.edms_adapter.models.employee.posts_roles import PostDto


class EmployeeIoDto(EdmsBaseDto):
    id: UUID | None = None
    create_date: datetime | None = None
    target_id: UUID | None = None
    target: EmployeeDto | None = None
    io_id: UUID | None = None
    io: EmployeeDto | None = None
    system: bool | None = None
    revocation_date: datetime | None = None
    transfer_docs: bool | None = None
    type: EmployeeIoType | None = None


class SecretaryRequest(EdmsBaseDto):
    target_id: UUID = Field(..., description="Идентификатор сотрудника за которого исполняют")
    io_ids: list[UUID] | None = Field(None, description="Идентификаторы сотрудников которые исполняют")


class EmployeeIoRequest(EdmsBaseDto):
    target_id: UUID
    io_id: UUID


class ScanSettingJsonB(EdmsBaseDto):
    """Placeholder for scan settings."""


class CurrentUserDto(EdmsBaseDto):
    """DTO reflecting the CustomUserDetails Java class."""

    principal: str | None = None
    id: UUID | None = None
    u_id: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    middle_name: str | None = None
    fired: bool | None = None
    active: bool | None = None
    organization_id: str | None = None
    full_post_name: str | None = None
    authorities: list[str] | None = None
    # /api/employee/me returns role UUIDs as ``roles`` (not roleIds).
    roles: set[UUID] | None = None
    role_ids: set[UUID] | None = None
    me_io: list[EmployeeIoDto] | None = None
    secretaries: list[EmployeeDto] | None = None
    post_id: int | None = None
    department_id: UUID | None = None
    department_org_id: str | None = None
    department: DepartmentDto | None = None
    post: PostDto | None = None
    group_ids: list[UUID] | None = None
    country: CountryDto | None = None
    localization: object | None = None
    subordinates_departments: list[UUID] | None = None
    subordinates: list[UUID] | None = None
    org_boss: bool = False
    widgets: bool = False
    scan_wia: bool = False
    doc_ellipsis: bool = False
    doc_ellipsis_row: int = 4
    show_event_design: bool = True
    settings: ScanSettingJsonB | None = None
    responsible_nomenclature_department_ids: list[UUID] | None = None
    archivist: bool = False
    grief_ids: set[UUID] | None = None
    views: list[object] | None = None


class UserLoginHistoryEntryDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="Идентификатор записи")
    employee_id: UUID | None = Field(None, description="Идентификатор сотрудника")
    create_date: datetime | None = Field(None, description="Дата создания")
    os: str | None = Field(None, description="Операционная система")
    user_agent: str | None = Field(None, description="User Agent")
    login: str | None = Field(None, description="Логин")
