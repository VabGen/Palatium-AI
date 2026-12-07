from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto


class ReferenceItemDto(EdmsBaseDto):
    id: UUID | int | None = None
    name: str | None = None
    active: bool | None = None
    create_date: datetime | None = None


class SubjectDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="Идентификатор тематики")
    name: str | None = Field(None, description="Наименование тематики")
    code: int | None = Field(None, description="Код тематики")
    parent_subject_id: UUID | None = Field(None, description="Идентификатор родительской тематики")
    parent_subject: SubjectDto | None = Field(None, description="Родительская тематика")
    active: bool | None = None
    deleted: bool | None = None
    create_date: datetime | None = None


class CurrencyDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    deleted: bool | None = None
    create_date: datetime | None = None
    code: str | None = None


class DeliveryMethodDto(EdmsBaseDto):
    id: int | None = None
    delivery_name: str | None = None
    aismv: bool | None = None
    kancler_next: bool | None = None
    active: bool | None = None
    system: bool | None = None
    create_date: datetime | None = None


class RegistrationJournalDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    journal_name: str | None = None
    counter_value: int | None = None
    active: bool | None = None
    create_date: datetime | None = None


class DocumentLanguageDto(EdmsBaseDto):
    id: UUID | None = None
    language_code: str | None = None
    active: bool | None = None


class CitizenTypeDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    report: bool | None = None
    create_date: datetime | None = None


class CitizenTypeRequest(EdmsBaseDto):
    id: UUID | None = None
    name: str
    report: bool
    active: bool


class BasicSearchRequest(EdmsBaseDto):
    search: str | None = None
    active: bool | None = None


class AdditionalDocumentTypeDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    deleted: bool | None = None
    create_date: datetime | None = None


class SolutionResultDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    create_date: datetime | None = None


class UnifiedDocumentationSystemDto(EdmsBaseDto):
    id: UUID | None = None
    code: str | None = None
    name: str | None = None
    active: bool | None = None


class OrgDto(EdmsBaseDto):
    """Organization model."""

    id: str | None = Field(None, description="Идентификатор организации")
    name: str | None = Field(None, description="Наименование организации")
    current_count: int | None = Field(None, description="Текущее кол-во активных учетных записей в СЭД")
    max_count: int | None = Field(None, description="Максимально кол-во активных учетных записей")
    active: bool | None = Field(None, description="Признак активена ли организация")


class InvestmentProgramDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    active: bool | None = None
    create_date: datetime | None = None
