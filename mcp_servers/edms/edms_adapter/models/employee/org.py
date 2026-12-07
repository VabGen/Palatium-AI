from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import BlockedField, EmployeeCreateType, GroupType
from mcp_servers.edms.edms_adapter.models.reference import OrgDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.employee.posts_roles import PostDto


class MiniUserInfoDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="ИД сотрудника")
    first_name: str | None = Field(None, description="Имя сотрудника")
    last_name: str | None = Field(None, description="Фамилия сотрудника")
    middle_name: str | None = Field(None, description="Отчество сотрудника")


class EmployeeDto(MiniUserInfoDto):
    """DTO model for Employee."""

    u_id: str | None = Field(None, description="Идентификатор аккаунта сотрудника")
    personal_number: str | None = Field(None, description="Персональный номер сотрудника")
    fired: bool | None = Field(None, description="Признак уволен ли сотрудник")
    active: bool | None = Field(None, description="Признак активен ли сотрудник")
    organization_id: str | None = None
    full_post_name: str | None = Field(None, description="ФИО сотрудника")
    post_id: int | None = Field(None, description="Идентификатор должности")
    post: PostDto | None = Field(None, description="Должность сотрудника")
    department_id: UUID | None = Field(None, description="Идентификатор департамента в котором работает сотрудник")
    department: DepartmentDto | None = Field(None, description="Департамент сотрудника")
    org: OrgDto | None = Field(None, description="Организация сотрудника")
    address: str | None = Field(None, description="Адрес")
    place: str | None = Field(None, description="Площадка")
    url: str | None = Field(None, description="URL")
    email: str | None = Field(None, description="E-mail")
    phone: str | None = Field(None, description="Телефон")
    extension_number: str | None = Field(None, description="Внутренний телефон")
    office_room: str | None = Field(None, description="Кабинет")
    ldap_name: str | None = Field(None, description="LDAP Имя")
    io: bool | None = Field(None, description="Является ИО")
    have_io: bool | None = Field(None, description="Присутствуют ИО")
    notify: bool | None = Field(None, description="Уведомлять ли сотрудника сообщениями на почту")
    create_date: datetime | None = None
    last_manual_avatar_upload_date: datetime | None = Field(None, description="Дата последней ручной загрузки аватара")
    create_type: EmployeeCreateType | None = None
    sid: str | None = None
    current_user_leader: bool | None = None
    blocked_fields: list[BlockedField] | None = None
    order: int | None = Field(0, description="Порядок сортировки")
    ios: list[EmployeeDto] | None = None
    secretary: list[EmployeeDto] | None = None


class UserInfoDto(EdmsBaseDto):
    first_name: Annotated[str | None, Field(description="Имя сотрудника")] = None
    last_name: Annotated[str | None, Field(description="Фамилия сотрудника")] = None
    middle_name: Annotated[str | None, Field(description="Отчество сотрудника")] = None
    author_post: Annotated[str | None, Field(description="Наименование должность сотрудника")] = None
    author_department_name: Annotated[str | None, Field(description="Наименование департамента сотрудника")] = None
    author_department: Annotated[DepartmentDto | None, Field(description="Департамент сотрудника")] = None
    author_department_id: Annotated[UUID | None, Field(description="Идентификатор департамента сотрудника")] = None
    author_department_org_id: str | None = None
    employee: Annotated[EmployeeDto | None, Field(description="Сотрудник")] = None
    employee_id: Annotated[UUID | None, Field(description="Идентификатор сотрудник")] = None
    employee_org_id: str | None = None


class DeputyLeaderDepartmentDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    department_id: UUID | None = None
    department_org_id: str | None = None
    department: DepartmentDto | None = None
    employee_id: UUID | None = None
    employee_org_id: str | None = None
    employee: EmployeeDto | None = None


class DepartmentEmployeeNomenclatureDto(EdmsBaseDto):
    id: UUID | None = None
    department_id: UUID | None = None
    department_org_id: str | None = None
    department: DepartmentDto | None = None
    employee_id: UUID | None = None
    employee: EmployeeDto | None = None


class DepartmentDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    external_id: str | None = None
    name: str | None = None
    number: str | None = None
    parent_department_id: UUID | None = None
    parent_department_org_id: str | None = None
    parent_department: DepartmentDto | None = None
    rank: str | None = None
    department_code: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    room: str | None = None
    leader_id: UUID | None = None
    leader_org_id: str | None = None
    leader: EmployeeDto | None = None
    employees: list[EmployeeDto] | None = None
    deputy_leaders: list[DeputyLeaderDepartmentDto] | None = None
    employee_nomenclatures: list[DepartmentEmployeeNomenclatureDto] | None = None
    create_date: datetime | None = None
    current_user_leader: bool | None = None
    order: int | None = 0
    child_department_write_nomenclature_affair: bool = False


class GroupDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = Field(None, max_length=255, min_length=1)
    type: GroupType
    mixed: bool
    create_date: datetime | None = None


class DepartmentFilter(EdmsBaseDto):
    name: str | None = Field(None, description="Наименование департамента/подразделения")
    number: str | None = Field(None, description="Номер департамента/подразделения в номенклатуре дел")
    parent_department_id: UUID | None = Field(None, description="Идентификатор родительского департамента/подразделения")
    rank: int | None = Field(None, description="Код сортировки")
    department_code: str | None = Field(None, description="Код департамента/подразделения")
    phone: str | None = Field(None, description="Телефон")
    email: str | None = Field(None, description="Email")
    address: str | None = Field(None, description="Адрес")
    room: str | None = Field(None, description="Площадка")
    leader_id: UUID | None = Field(None, description="Идентификатор руководителя департамента/подразделения")
    employees: list[EmployeeDto] | None = Field(None, description="Список сотрудников департамента/подразделения")
    ids: list[UUID] | None = None
    responsible_deps: bool = False
    includes: list[str] | None = Field(None, description="Список моделей которые могу быть добавлены при отображении")
