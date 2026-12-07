from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import UserInfoDto
from mcp_servers.edms.edms_adapter.models.enums import ArgumentType, RefType
from mcp_servers.edms.edms_adapter.models.reference import AdditionalDocumentTypeDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import AttachmentDto
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentDto


class ExecutionDocumentStatCount(EdmsBaseDto):
    work: int = 0
    limited: int = 0
    expire: int = 0


class UserSmdoStat(EdmsBaseDto):
    new: Annotated[int, Field(alias="new")] = 0
    new_appeal: int = 0
    dispath: int = 0
    failed: int = 0


class CustomViewDto(EdmsBaseDto):
    id: UUID | None = None
    name: Annotated[str | None, Field(max_length=50)] = None
    columns: list[object] | None = None
    filter: dict[str, object] | None = None
    employee_id: UUID | None = None
    default_sort_column: Annotated[str | None, Field(max_length=100)] = None
    default_sort_direction: Annotated[str | None, Field(max_length=10)] = None


class OrgKey(EdmsBaseDto):
    id: UUID
    organization_id: str


class FunctionDefinition(EdmsBaseDto):
    name: str | None = None
    args: list[ArgumentDefinition] | None = None


class ArgumentDefinition(EdmsBaseDto):
    type: ArgumentType | None = None
    value: str | None = None
    refs: list[RefType] | None = None


class CountResult(EdmsBaseDto):
    count: int = 0


class DocumentBasedExistingBody(EdmsBaseDto):
    document_link_copy_type: str = "NONE"
    document_introduction_copy_type: str = "NONE"
    recipient_copy_type: str = "NONE"
    attachment_copy_type: str = "NONE"
    document_formula_copy_type: str | None = None
    document_affairs_copy_type: str = "DOCUMENT"
    process_copy_type: str
    base_fields_copy_type: str
    responsible_executors_copy_type: str = "NONE"


class ExecutionTaskStatCount(EdmsBaseDto):
    work: int = 0
    limited: int = 0
    expire: int = 0


class TaskExecutionStatByPeriod(EdmsBaseDto):
    count: int = 0


class DocumentQuestionDto(EdmsBaseDto):
    id: UUID | None = None
    question_number: Annotated[int | None, Field(description="Номер вопроса")] = None
    question: Annotated[str | None, Field(description="Формулировка вопроса")] = None
    document_id: UUID | None = None
    document_org_id: str | None = None
    document: DocumentDto | None = None
    document_meeting_question_id: Annotated[UUID | None, Field(description="Идентификатор документа заседания")] = None
    document_meeting_question_org_id: Annotated[
        str | None, Field(description="Идентификатор организации документа заседания")
    ] = None
    document_meeting_question: DocumentDto | None = None
    speakers: Annotated[list[SpeakerDto] | None, Field(description="Список докладчиков")] = None


class SpeakerDto(EdmsBaseDto):
    id: UUID | None = None
    document_id: UUID | None = None
    document_org_id: str | None = None
    document: DocumentDto | None = None
    executor: UserInfoDto | None = None
    type: str | None = None


class AdditionalDocumentDto(EdmsBaseDto):
    id: UUID | None = None
    document_id: UUID | None = None
    additional_document_type_id: UUID | None = None
    additional_document_type: AdditionalDocumentTypeDto | None = None
    parent_id: UUID | None = None
    parent: AdditionalDocumentDto | None = None
    attachments: list[AdditionalDocumentAttachmentDto] | None = None
    responsibles: list[AdditionalDocumentResponsibleDto] | None = None
    date: datetime | None = None
    doc_number: str | None = None
    author: UserInfoDto | None = None
    note: str | None = None
    create_date: datetime | None = None


class AdditionalDocumentAttachmentDto(EdmsBaseDto):
    id: UUID | None = None
    attachment: AttachmentDto | None = None
    additional_document_id: UUID | None = None
    additional_document_org_id: str | None = None
    create_date: datetime | None = None


class AdditionalDocumentResponsibleDto(EdmsBaseDto):
    id: UUID | None = None
    additional_document_id: UUID | None = None
    additional_document_org_id: str | None = None
    executor: UserInfoDto | None = None
    create_date: datetime | None = None
