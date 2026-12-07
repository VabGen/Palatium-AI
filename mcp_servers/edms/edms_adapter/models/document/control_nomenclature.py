from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import DepartmentDto, UserInfoDto
from mcp_servers.edms.edms_adapter.models.reference import StoragePeriodDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import (
        AttachmentDto,
        AttachmentSignature,
    )
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentDto


class DocumentPreNomenclatureDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор документа в номенклатуре")] = None
    document_id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    document: Annotated[DocumentDto | None, Field(description="Документ")] = None
    nomenclature_affair_id: Annotated[UUID | None, Field(description="Идентификатор номенклатуры")] = None
    nomenclature_affair: Annotated[NomenclatureAffairDto | None, Field(description="Номенклатура дел")] = None
    write_off: Annotated[bool | None, Field(description="Метка списания")] = None
    deleted: bool | None = None


class NomenclatureAffairDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор номенклатуры дел")] = None
    external_id: str | None = None
    organization_id: str | None = None
    status: str | None = None
    create_type: str | None = None
    calendar_year: int | None = None
    transitional_affair: bool | None = None
    collecting_start: datetime | None = None
    collecting_end: datetime | None = None
    personnel: bool | None = None
    active: bool | None = None
    department_id: UUID | None = None
    department: DepartmentDto | None = None
    name: str | None = None
    index: str | None = None
    storage_period_id: UUID | None = None
    period: StoragePeriodDto | None = None
    article_number: str | None = None
    storage_place: str | None = None
    note: str | None = None
    attachment: AttachmentDto | None = None
    department_path: list[DepartmentDto] | None = None
    write_off: bool | None = None
    doc_counter: int | None = None
    inner_inventory_data: object | None = None
    expiration_date: int | None = None
    expiration_date_full: datetime | None = None
    method_assembly_type: str | None = None
    expertise_type: str | None = None
    expertise: bool = False
    document_classes_id: UUID | None = None
    document_classes: object | None = None
    count_sheets: int | None = None
    number_pages_per_volume: int | None = None
    case_file_cover: object | None = None
    certification_sheet: object | None = None
    acceptance_inventory_id: UUID | None = None
    acceptance_inventory_org_id: str | None = None
    acceptance_inventory: object | None = None
    has_inner: bool = False
    has_inner_archive: bool = False
    archive_date: datetime | None = None
    who_accepted: UserInfoDto | None = None
    fund_id: UUID | None = None
    fund_org_id: str | None = None
    fund: object | None = None
    shelving_shelve_id: UUID | None = None
    shelving_shelve_org_id: str | None = None
    shelving_shelve: object | None = None
    information: str | None = None
    case_file_cover_id: UUID | None = None
    certification_sheet_id: UUID | None = None
    destruction_acts: list[object] | None = None
    document_size: int = 0
    hash_ed: Annotated[str | None, Field(alias="hashED")] = None
    signs: list[AttachmentSignature] | None = None
    completed: bool = False
