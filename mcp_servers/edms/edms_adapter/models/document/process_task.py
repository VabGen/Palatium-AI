from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import (
    UserInfoDto,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    PeriodTaskInterval,
    TaskStatus,
    TaskType,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import (
        AttachmentDto,
    )
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentDto
    from mcp_servers.edms.edms_adapter.models.document.control import ControlDto


class TaskExecutionResult(EdmsBaseDto):
    success: bool = True
    message: str | None = None


class ChildTaskInfo(EdmsBaseDto):
    id: UUID | None = None
    count: int = 0
    children: list[TaskDto] = Field(default_factory=list)


class TasksAndProjectsDto(EdmsBaseDto):
    tasks: list[TaskDto] = Field(default_factory=list)
    task_projects: list[TaskProjectDto] = Field(default_factory=list)


class TaskDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор поручения")] = None
    external_id: str | None = None
    type: TaskType | None = None
    organization_id: str | None = None
    parent_id: Annotated[UUID | None, Field(description="Идентификатор родительского поручения")] = None
    parent_org: str | None = None
    document_reg_date: datetime | None = None
    task_number: Annotated[str | None, Field(description="Номер поручения")] = None
    create_date: Annotated[datetime | None, Field(description="Дата создания поручения")] = None
    task_status: TaskStatus | None = None
    author: Annotated[UserInfoDto | None, Field(description="Автор поручения")] = None
    task_executors: Annotated[
        list[TaskExecutorsDto] | None,
        Field(description="Список исполнителей поручения"),
    ] = None
    planed_date_end: Annotated[datetime | None, Field(description="Запланированная дата окончания")] = None
    real_date_end: Annotated[datetime | None, Field(description="Реальная дата окончания")] = None
    task_change_date_requests: Annotated[list[object] | None, Field(description="Список изменений переносов")] = None
    task_text: Annotated[str | None, Field(description="Текст поручения")] = None
    on_control: Annotated[bool | None, Field(description="Признак контроля")] = None
    remove_control: Annotated[bool | None, Field(description="Метка снятия с контроля")] = None
    control: Annotated[ControlDto | None, Field(description="Контроль поручения")] = None
    document_id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    document_org_id: str | None = None
    document: Annotated[DocumentDto | None, Field(description="Документ")] = None
    revision: Annotated[bool | None, Field(description="Признак доработки")] = None
    count_exec: Annotated[int | None, Field(description="Количество исполнителей")] = None
    document_reg_num: Annotated[str | None, Field(description="Рег номер документа")] = None
    period_task_parent_number: str | None = None
    parent_task_number: str | None = None
    count_completed_exec: Annotated[int | None, Field(description="Количество исполнивших")] = None
    date_request_count: int | None = None
    executed_date_request_count: int | None = None
    endless: Annotated[bool | None, Field(description="Без срока исполнения")] = None
    period_task: bool = False
    period_task_count: int | None = None
    period: PeriodTaskInterval | None = None
    period_task_parent_id: UUID | None = None
    period_task_parent_org_id: str | None = None
    first_execution: datetime | None = None


class TaskExecutorsDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор исполнителя поручения")] = None
    organization_id: str | None = None
    task_id: Annotated[UUID | None, Field(description="Идентификатор поручения")] = None
    task_org_id: str | None = None
    task: TaskDto | None = Field(None, description="Поручение")
    create_date: Annotated[datetime | None, Field(description="Дата назначения")] = None
    executed_date: Annotated[datetime | None, Field(description="Дата исполнения")] = None
    executor: Annotated[UserInfoDto | None, Field(description="Исполнитель поручения")] = None
    task_document_links: list[DocumentDto] | None = Field(None, description="Список документов исполнения")
    attachments: list[AttachmentDto] | None = Field(None, description="Список вложений прикрепленных к поручению")
    responsible: Annotated[bool | None, Field(description="Ответственный исполнитель")] = None
    executed_by_execute_for_all: Annotated[bool | None, Field(description="Исполнен методом выполнения за всех")] = None
    executed_for_all: Annotated[bool | None, Field(description="Исполнил за всех")] = None
    revision: Annotated[bool | None, Field(description="Отправлено на доработку")] = None
    parent_task_id: Annotated[UUID | None, Field(description="ИД родительского поручения")] = None
    stamp_text: Annotated[str | None, Field(description="Текст исполнения поручения")] = None
    link_count: Annotated[int | None, Field(description="Кол-во ссылок на документы")] = None
    execution_doc_count: Annotated[int | None, Field(description="Кол-во загруженных файлов")] = None
    child_task_count: int | None = None


class TaskProjectDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    document_reg_num: str | None = None
    document_reg_date: datetime | None = None
    type: TaskType | None = None
    parent_id: UUID | None = None
    parent_org: str | None = None
    parent_task: TaskDto | None = None
    create_date: datetime | None = None
    author: UserInfoDto | None = None
    task_executors: list[TaskExecutorsDto] | None = None
    planed_date_end: datetime | None = None
    task_text: str | None = None
    document_id: UUID | None = None
    document_org_id: str | None = None
    count_exec: int = 0
