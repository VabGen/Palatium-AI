from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import AccessGriefDto, EmployeeDto
from mcp_servers.edms.edms_adapter.models.enums import DocCategory, RequiredFieldEnum
from mcp_servers.edms.edms_adapter.models.reference import RegistrationJournalDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import AttachmentDto
    from mcp_servers.edms.edms_adapter.models.document.card_document import DocumentTypeDto
    from mcp_servers.edms.edms_adapter.models.document.control import ControlTypeDto
    from mcp_servers.edms.edms_adapter.models.document.correspondents import CorrespondentDto
    from mcp_servers.edms.edms_adapter.models.document.process import (
        BpmnProcessDirectoryDto,
        DirectoryProcessDefinition,
    )


class DocumentFormField(EdmsBaseDto):
    id: str | None = None
    payload: dict[str, object] | None = None


class DocumentFormDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор формы документа")] = None
    name: Annotated[str, Field(description="Наименование формы документа", min_length=1)]
    document_constant: Annotated[DocCategory, Field(description="Константа документа")]
    active: Annotated[bool, Field(description="Признак активен ли форма документа")] = True
    system: Annotated[bool, Field(description="Признак системной формы документа")] = False
    document_type_id: Annotated[int, Field(description="Идентификатор типа документа")]
    document_type: DocumentTypeDto | None = None
    general: Annotated[dict[str, object] | None, Field(description="Общие настройки формы")] = None
    fields: Annotated[list[DocumentFormField] | None, Field(description="Поля формы документа")] = None


class DocumentProfileDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор профиля документа")] = None
    organization_id: str | None = None
    name: Annotated[str | None, Field(description="Наименование профиля документа")] = None
    formula: Annotated[list[str] | None, Field(description="Формула рег. номера")] = None
    auto_create_incoming_doc: bool | None = None
    active: bool | None = None
    document_type_id: int | None = None
    deployment_id: str | None = None
    journal_id: UUID | None = None
    registration_journal: RegistrationJournalDto | None = None
    document_type: DocumentTypeDto | None = None
    document_category: DocCategory | None = None
    doc_author_id: UUID | None = None
    doc_author: EmployeeDto | None = None
    correspondent_id: UUID | None = None
    correspondent: CorrespondentDto | None = None
    days_execution: int | None = None
    auto_registration: bool | None = None
    auto_routing: bool | None = None
    auto_control: bool | None = None
    control_days: int | None = None
    control_type: ControlTypeDto | None = None
    control_type_id: UUID | None = None
    process_directory_id: UUID | None = None
    process_directory: BpmnProcessDirectoryDto | None = None
    xml: str | None = None
    process_definition: list[DirectoryProcessDefinition] | None = None
    retry_prefix: str | None = None
    retry_postfix: str | None = None
    identical_prefix: str | None = None
    identical_postfix: str | None = None
    repetition_counter_initial: int | None = None
    identity_counter_initial: int | None = None
    anonymous_suffix: str | None = None
    collective_suffix: str | None = None
    required_field: list[RequiredFieldEnum] | None = None
    access: bool | None = None
    access_entry_count: int | None = None
    create_date: datetime | None = None
    appeal_organization_journal_id: UUID | None = None
    appeal_organization_journal_org_id: str | None = None
    appeal_organization_journal: RegistrationJournalDto | None = None
    access_grief_id: UUID | None = None
    access_grief: AccessGriefDto | None = None
    enable_access_grief: bool = False
    contract_typical: bool | None = None
    document_form_id: UUID | None = None
    document_form: DocumentFormDto | None = None


class ProfileContractAttachmentDto(EdmsBaseDto):
    id: Annotated[
        UUID | None,
        Field(description="Идентификатор вложения шаблона договора в профиле документа"),
    ] = None
    document_profile_id: Annotated[UUID | None, Field(description="Идентификатор профиля документа")] = None
    document_profile_org_id: Annotated[str | None, Field(description="Идентификатор организации профиля документа")] = None
    document_profile: DocumentProfileDto | None = None
    attachment: Annotated[
        AttachmentDto | None,
        Field(description="Файл шаблона печатной формы для договора"),
    ] = None
    tag: Annotated[list[str] | None, Field(description="Список меток шаблона")] = None
    template: Annotated[bool, Field(description="Наличие меток")] = False
    upload_date: Annotated[datetime | None, Field(description="Дата загрузки")] = None


class ProfileAttachmentDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    size: int | None = None
    upload_date: datetime | None = None
    minio_name: str | None = None
    bucket_name: str | None = None
    profile_id: UUID | None = None
