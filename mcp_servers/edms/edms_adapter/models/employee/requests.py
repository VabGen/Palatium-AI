from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.employee.posts_roles import RoleDto
    from mcp_servers.edms.edms_adapter.models.employee.session import EmployeeIoRequest


class EmployeeRequest(EdmsBaseDto):
    id: UUID | None = Field(None, description="Идентификатор сотрудника")
    u_id: str = Field(..., description="Идентификатор аккаунта сотрудника")
    first_name: str = Field(..., description="Имя сотрудника")
    last_name: str = Field(..., description="Фамилия сотрудника")
    middle_name: str | None = Field(None, description="Отчество сотрудника")
    personal_number: str | None = Field(None, description="Персональный номер сотрудника")
    ldap_name: str | None = Field(None, description="LDAP Имя")
    address: str | None = Field(None, description="Адрес")
    phone: str | None = Field(None, description="Телефон")
    extension_number: str | None = Field(None, description="Внутренний телефон")
    office_room: str | None = Field(None, description="Кабинет")
    email: str | None = Field(None, description="E-mail")
    place: str | None = Field(None, description="Площадка")
    post_id: int | None = Field(None, description="Идентификатор должности")
    url: str | None = Field(None, description="URL")
    department_id: UUID = Field(..., description="Идентификатор департамента в котором работает сотрудник")
    order: int = Field(0, description="Порядок сортировки")


class EmployeeAddRequest(EdmsBaseDto):
    employee: EmployeeRequest
    io_add: EmployeeIoRequest | None = None
    secretary_add: list[UUID] | None = None


class EmployeeUpdateRequest(EdmsBaseDto):
    employee: EmployeeRequest
    io_add: EmployeeIoRequest | None = None
    io_delete: UUID | None = None
    secretary_add: list[UUID] | None = None
    secretary_delete: list[UUID] | None = None


class BasicSearchEmployeeRequest(EdmsBaseDto):
    search: str | None = None
    active: bool | None = None
    fired: bool | None = None
    department_id: UUID | None = None


class EmployeeFilterInclude(StrEnum):
    POST = "POST"
    IO = "IO"
    DEPARTMENT = "DEPARTMENT"


class EmployeeFilter(EdmsBaseDto):
    first_name: str | None = Field(None, description="Имя сотрудника")
    last_name: str | None = Field(None, description="Фамилия сотрудника")
    middle_name: str | None = Field(None, description="Отчество сотрудника")
    fired: bool | None = Field(None, description="Признак уволен ли сотрудник")
    active: bool | None = Field(None, description="Признак активен ли сотрудник")
    full_post_name: str | None = Field(None, description="ФИО сотрудника")
    post_id: int | None = Field(None, description="Идентификатор должности")
    ids: list[UUID] | None = Field(None, description="Список идентификаторов")
    department_id: list[UUID] | None = Field(None, description="Идентификатор департамента в котором работает сотрудник")
    employee_leader_department_id: UUID | None = Field(None, description="Где сотрудник непосредственно их руководитель")
    include_child_leaders_employee_leader_department_id: bool | None = None
    employee_leader_department_all_id: UUID | None = Field(None, description="Где сотрудник руководитель (включая дочерние)")
    only_leaders_employee_leader_department_all: bool | None = None
    includes: list[EmployeeFilterInclude] | None = Field(
        None, description="Список моделей которые могу быть добавлены при отображении"
    )
    org_id: str | None = Field(None, description="ИД филиала")
    exclude_role_id: UUID | None = None
    exclude_group_id: UUID | None = None
    exclude_personal_group_id: UUID | None = None
    grief_id: UUID | None = None
    exclude_grief_id: UUID | None = None
    exclude_ids: list[UUID] | None = None
    all: bool | None = None
    child_departments: bool = Field(
        False,
        description="Признак поиска по всех коллег включая дочернии подразделения",
    )


class EmployeeApi(EdmsBaseDto):
    """Simplified model for employee management."""

    id: UUID | None = Field(None, description="Идентификатор сотрудника")
    u_id: str = Field(..., description="Идентификатор аккаунта сотрудника")
    first_name: str = Field(..., description="Имя сотрудника")
    last_name: str = Field(..., description="Фамилия сотрудника")
    middle_name: str | None = Field(None, description="Отчество сотрудника")
    fired: bool = Field(..., description="Признак уволен ли сотрудник")
    active: bool = Field(..., description="Признак активен ли сотрудник")
    full_post_name: str | None = Field(None, description="ФИО сотрудника")
    roles: set[RoleDto] = Field(..., description="Список ролей")
    post_id: int | None = Field(None, description="Идентификатор должности")
    department_id: UUID = Field(..., description="Идентификатор департамента в котором работает сотрудник")
