from __future__ import annotations

from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import (
    DepartmentDto,
    EmployeeDto,
    GroupDto,
    RoleDto,
    TaskType,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    AcceptanceInventoryStatus,
    CreateType,
    DestructionActStatus,
    DocCategory,
    DocumentProfileAccessLinkType,
    DocumentStatus,
    Merge,
    NomenclatureDepartmentStatus,
    PermissionType,
    ResolvePolicy,
    SummaryNomenclatureDepartmentStatus,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentProfileDto


class DocumentAccessEntryDto(EdmsBaseDto):
    id: UUID | None = None
    document_id: UUID | None = None
    document_org_id: str | None = None
    task_id: UUID | None = None
    employee_id: UUID | None = None
    department_id: UUID | None = None
    department_org_id: str | None = None
    role_id: UUID | None = None
    group_id: UUID | None = None
    group_organization_id: str | None = None
    access_id: UUID | None = None
    source_id: str | None = None
    link_type: str | None = None
    entry_type: str | None = None
    employee: EmployeeDto | None = None
    department: DepartmentDto | None = None
    role: RoleDto | None = None
    group: GroupDto | None = None


class ProfileAccessGroupDto(EdmsBaseDto):
    id: UUID | None = None
    group_id: UUID | None = None
    group: GroupDto | None = None
    profile: DocumentProfileDto | None = None
    profile_id: UUID | None = None


class ProfileAccessEmployeeDto(EdmsBaseDto):
    id: UUID | None = None
    employee_id: UUID | None = None
    employee: EmployeeDto | None = None
    profile: DocumentProfileDto | None = None
    profile_id: UUID | None = None


class DocumentProfileAccessEntryDto(EdmsBaseDto):
    id: UUID | None = None
    document_profile_id: UUID | None = None
    document_profile_org_id: str | None = None
    employee_id: UUID | None = None
    employee: EmployeeDto | None = None
    department_id: UUID | None = None
    department: DepartmentDto | None = None
    department_org_id: str | None = None
    role_id: UUID | None = None
    role: RoleDto | None = None
    group_id: UUID | None = None
    group: GroupDto | None = None
    group_organization_id: str | None = None
    access_id: UUID | None = None
    source_id: str | None = None
    link_type: DocumentProfileAccessLinkType | None = None


class RoleMergeDto(EdmsBaseDto):
    role_id: Annotated[UUID | None, Field(description="ИД роли")] = None
    merge: Annotated[Merge | None, Field(description="Политика обработки слияния ИД")] = None


class PermissionDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="ИД")
    system_name: str | None = Field(None, description="Системное имя")
    name: str | None = Field(None, description="Наименование")
    type: PermissionType | None = Field(None, description="Тип")
    doc_status: DocumentStatus | None = Field(None, description="Статус документа")
    doc_category: DocCategory | None = Field(None, description="Тип документа")
    profile_id: UUID | None = Field(None, description="ИД профиля документа")
    profile: DocumentProfileDto | None = Field(None, description="Профиль документа")
    merge_roles: list[RoleMergeDto] | None = Field(None, description="Политика обработки слияния ИД")
    process_completed: bool | None = Field(None, description="Признак выполнения процесса")
    current_step_completed: bool | None = Field(None, description="Признак выполнения текущего этапа")
    last_step: bool | None = Field(None, description="Признак того что текущий этап является последним")
    process_started: bool | None = Field(None, description="Признак того что процесс начал выполнение")
    on_control: bool | None = Field(None, description="Документ стоит на контроле")
    task_on_control: bool | None = Field(None, description="Поручение стоит на контроле")
    resolve_policy: ResolvePolicy | None = Field(None, description="Политики обработки доступа")
    has_reg_number: bool | None = Field(None, description="Регномер")
    document_has_items: list[str] | None = Field(None, description="Типы этапов в документе при которых доступно")
    create_type: CreateType | None = Field(None, description="Типсоздания документа")
    task_completed: bool | None = Field(None, description="Поручение исполненно")
    task_on_revision: bool | None = Field(None, description="Поручение на доработке")
    child_task: bool | None = Field(None, description="Дочернее поручение")
    task_type: TaskType | None = Field(None, description="Тип поручения")
    task_begin_execution: bool | None = Field(None, description="Поручение начало исполнение")
    archive: bool | None = Field(None, description="Документ находится в архиве")
    task_create_by_period: bool | None = Field(None, description="Поручение создано для из-за переодического выполнения")
    has_period_tasks: bool | None = Field(
        None,
        description="На основании этого поручения были созданны переодические поручения",
    )
    nomenclature_department_status: NomenclatureDepartmentStatus | None = Field(
        None, description="Статус нумераторы подразделения"
    )
    summary_nomenclature_department_status: SummaryNomenclatureDepartmentStatus | None = Field(
        None, description="Сводный статус подразделения"
    )
    destruction_act_status: DestructionActStatus | None = Field(None, description="Статус акта уничтожения")
    acceptance_inventory_status: AcceptanceInventoryStatus | None = None


class PermissionRoleDto(EdmsBaseDto):
    id: UUID | None = None
    role: RoleDto | None = None
    role_id: UUID | None = None
    permission: PermissionDto | None = None
    permission_id: UUID | None = None
