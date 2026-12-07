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
    DocumentProcessType,
    ProcessEmployeeActionQueueType,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentDto


class DocumentNextProcessRequest(EdmsBaseDto):
    id: Annotated[UUID, Field(description="Ид документа")]
    next_id: Annotated[UUID, Field(description="Ид следующего этапа")]
    employees: Annotated[list[UUID] | None, Field(description="Ид исполнителей")] = None


class DocumentCancelAction(EdmsBaseDto):
    id: UUID
    comment: str | None = None


class DocumentAismvRecreateRequest(EdmsBaseDto):
    id: UUID
    profile_id: UUID


class DocumentProcessDto(EdmsBaseDto):
    id: UUID | None = None
    current_id: Annotated[UUID | None, Field(description="Идентификатор текущего этапа процесса")] = None
    current: Annotated[DocumentProcessItemDto | None, Field(description="Текущий этап процесса")] = None
    next_id: Annotated[UUID | None, Field(description="Идентификатор следующего этапа процесса")] = None
    next: Annotated[DocumentProcessItemDto | None, Field(description="Следующий этап процесса")] = None
    document_id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    items: Annotated[list[DocumentProcessItemDto] | None, Field(description="Список этапов процесса")] = None
    completed: Annotated[bool | None, Field(description="Признак прошел ли документ все этапы")] = None
    started: Annotated[bool | None, Field(description="Признак начал ли документ движение по маршруту")] = None


class DocumentProcessItemDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор этапа процесса")] = None
    type: DocumentProcessType | None = None
    order: Annotated[int | None, Field(description="Порядковый номер")] = None
    name: Annotated[str | None, Field(description="Наименование")] = None
    days: Annotated[int | None, Field(description="Количество дней исполнения")] = None
    start: Annotated[datetime | None, Field(description="Дата начала этапа процесса")] = None
    end: Annotated[datetime | None, Field(description="Дата окончания этапа процесса")] = None
    file_sign: bool | None = None
    completed: Annotated[bool, Field(description="Признак был ли завершен этап процесса")] = False
    started: Annotated[bool, Field(description="Признак был ли начаты действия по этапу процесса")] = False
    executors: Annotated[
        list[DocumentProcessExecutorDto] | None,
        Field(description="Список исполнителей этапа процесса"),
    ] = None
    process_id: Annotated[UUID | None, Field(description="Идентификатор процесса")] = None
    next_executor_id: Annotated[UUID | None, Field(description="ИД следующего исполнителя")] = None
    action_queue_type: Annotated[
        ProcessEmployeeActionQueueType | None,
        Field(description="Тип исполнения процесса"),
    ] = None
    task_definition_key: Annotated[str | None, Field(description="ИД таски из дефинишена")] = None
    document_id: UUID | None = None


class AutoControl(EdmsBaseDto):
    auto_control: bool | None = None
    control_days: int | None = None
    control_type_id: UUID | None = None
    control_type_org_id: str | None = None


class DocumentResponsibleExecutorDto(EdmsBaseDto):
    id: UUID | None = None
    document_id: UUID | None = None
    document: DocumentDto | None = None
    executor: UserInfoDto | None = None


class DocumentProcessExecutorDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор исполнителя процесса в документе")] = None
    start: Annotated[datetime | None, Field(description="Дата начала исполнения")] = None
    execution_end: Annotated[datetime | None, Field(description="Дата окончания исполнения")] = None
    end: Annotated[datetime | None, Field(description="Дата окончания исполнения")] = None
    document_process_item_id: Annotated[UUID | None, Field(description="Идентификатор этапа процесса")] = None
    comment: Annotated[str | None, Field(description="Комментарий")] = None
    result: Annotated[bool | None, Field(description="Признак результата исполнения")] = None
    executor: Annotated[UserInfoDto | None, Field(description="Исполнитель")] = None
    order: Annotated[int | None, Field(description="Позиция исполнителя в процессе")] = None


class ProcessItemExecutorEntry(EdmsBaseDto):
    employee_id: UUID | None = None
    group_id: UUID | None = None
    department_id: UUID | None = None


class IntroductionDto(EdmsBaseDto):
    id: UUID | None = None
    create_date: datetime | None = None
    author: UserInfoDto | None = None
    document_id: UUID | None = None
    introduction_date: datetime | None = None
    introduction_stamp: UserInfoDto | None = None
    comment: str | None = None
