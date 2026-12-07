from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import EmployeeDto


class ControlDto(EdmsBaseDto):
    id: UUID | None = None
    control_type_id: Annotated[UUID | None, Field(description="Идентификатор типа контроля")] = None
    control_type_org_id: str | None = None
    control_type: Annotated[ControlTypeDto | None, Field(description="Тип контроля")] = None
    control_date_start: Annotated[datetime | None, Field(description="Дата начала контроля")] = None
    control_plan_date_end: Annotated[datetime | None, Field(description="Планируемая дата окончания контроля")] = None
    control_real_date_end: Annotated[datetime | None, Field(description="Реальная дата окончания контроля")] = None
    control_term_days: Annotated[int | None, Field(description="Срок контроля в днях")] = None
    control_initiator: Annotated[EmployeeDto | None, Field(description="Сотрудник который поставил на контроль")] = None
    control_initiator_id: Annotated[
        UUID | None,
        Field(description="Идентификатор сотрудника который поставил на контроль"),
    ] = None
    control_employee: Annotated[EmployeeDto | None, Field(description="Контролер")] = None
    control_employee_id: Annotated[UUID | None, Field(description="Идентификатор контролера")] = None
    control_employee_ids: Annotated[
        list[UUID] | None,
        Field(description="Идентификаторы контролёров"),
    ] = None
    control_executor: Annotated[EmployeeDto | None, Field(description="Сотрудник который снял с контроля")] = None
    control_executor_id: Annotated[
        UUID | None,
        Field(description="Идентификатор сотрудника который снял с контроля"),
    ] = None
    on_control: Annotated[bool | None, Field(description="Активен ли сейчас контроль")] = None
    remove_control: Annotated[bool | None, Field(description="Метка снятия с контроля")] = None
    control_employees: list[EmployeeDto] | None = None


class ControlTypeDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор типа контроля")] = None
    organization_id: str | None = None
    name: Annotated[str | None, Field(description="Наименование типа контроля")] = None
    short_name: Annotated[str | None, Field(description="Краткое наименование")] = None
    term: Annotated[int | None, Field(description="Срок контроля (дней)")] = None
    employees: list[EmployeeDto] | None = None
    active: Annotated[bool | None, Field(description="Признак активности")] = None
    deleted: bool | None = None
    create_date: datetime | None = None
