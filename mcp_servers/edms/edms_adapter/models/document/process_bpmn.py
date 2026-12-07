from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import (
    DepartmentDto,
    EmployeeDto,
    GroupDto,
    UserInfoDto,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    DocCategory,
    DocumentProcessType,
    ProcessEmployeeActionQueueType,
    RepeatExecutionPolicy,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.process_document import (
        ProcessItemExecutorEntry,
    )


class BpmnProcessActivityDto(EdmsBaseDto):
    xml: str | None = None
    activities: list[object] | None = None
    transient_activities: list[str] | None = None
    parsed: list[object] | None = None
    history: set[str] | None = None
    transient_end: list[str] | None = None
    transient_start: list[str] | None = None
    incidents: list[object] = Field(default_factory=list)


class BpmnProcessDirectoryDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    name: str | None = None
    file_name: str | None = None
    deployment_id: str | None = None
    doc_category: DocCategory | None = None
    create_date: datetime | None = None
    deleted: bool = False
    active: bool = True


class KanbanBoard(EdmsBaseDto):
    columns: list[object] = Field(default_factory=list)


class DirectoryProcessDefinition(EdmsBaseDto):
    order: Annotated[int, Field(description="Порядковый номер процесса", ge=1)]
    employees: Annotated[
        list[DirectoryProcessEmployee] | None,
        Field(description="Список сотрудников (исполнителей) процесса"),
    ] = None
    type: DocumentProcessType
    profile_id: UUID | None = None
    name: Annotated[str, Field(description="Наименование процесса", max_length=254)]
    days: Annotated[int | None, Field(description="Количество дней для исполнения процесса")] = None
    emp_action_queue_type: Annotated[
        ProcessEmployeeActionQueueType | None,
        Field(description="Тип выполнения действий в процессе, null = ANY"),
    ] = None


class DirectoryProcessEmployee(EdmsBaseDto):
    order: Annotated[int, Field(description="Порядковый номер в процессе")]
    employee: Annotated[EmployeeDto, Field(description="Участник процесса")]


class BpmnProcessDirectoryRequest(EdmsBaseDto):
    id: UUID | None = None
    name: Annotated[str, Field(min_length=1)]
    xml: Annotated[str, Field(min_length=1)]
    doc_category: DocCategory
    active: bool


class BpmnProcessItemDefinitionDto(EdmsBaseDto):
    document_process_item_id: UUID | None = None
    activity_id: str | None = None
    started: bool | None = None
    completed: bool | None = None
    name: str | None = None
    days: int | None = None
    action_queue_type: ProcessEmployeeActionQueueType | None = None
    type: DocumentProcessType | None = None
    executors: list[BpmnProcessItemExecutorDefinitionDto] | None = None
    one_for_all: bool | None = None
    transient_execution: bool | None = None
    auto_registration: bool | None = None
    file_sign: bool | None = None
    remove_control_after_execution_complete: bool | None = None
    wait_control_remove_for_execution_complete: bool | None = None
    repeat_execution_policy: RepeatExecutionPolicy | None = None
    complete_after_reject_count: int | None = None
    reject_count: int | None = None


class BpmnProcessItemExecutorDefinitionDto(EdmsBaseDto):
    id: UUID | None = None
    comment: str | None = None
    document_process_item_id: UUID | None = None
    end: datetime | None = None
    execution_end: datetime | None = None
    result: bool | None = None
    start: datetime | None = None
    order: int | None = None
    executor: UserInfoDto | None = None
    group_id: UUID | None = None
    group: GroupDto | None = None
    department_id: UUID | None = None
    department: DepartmentDto | None = None


class CamundaProcessItemDefinitionRequest(EdmsBaseDto):
    days: int | None = None
    complete_after_reject_count: int = 0
    repeat_execution_policy: RepeatExecutionPolicy = RepeatExecutionPolicy.ALL
    auto_registration: bool = False
    transient_execution: bool = False
    one_for_all: bool = False
    file_sign: bool | None = None
    remove_control_after_execution_complete: bool | None = None
    wait_control_remove_for_execution_complete: bool | None = None
    action_queue_type: ProcessEmployeeActionQueueType | None = None
    employees: list[ProcessItemExecutorEntry] | None = None


class BpmnStartBeforeRequest(EdmsBaseDto):
    id: str
    employees: list[UUID] | None = None


class SwapExecutorRequest(EdmsBaseDto):
    employee_id: UUID
    comment: str | None = None
    execution_end: datetime | None = None
    new_executor: ProcessItemExecutorEntry
