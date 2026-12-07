from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import UserInfoDto
from mcp_servers.edms.edms_adapter.models.enums import ContractControlPointStatus, DocumentLinkType

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import AttachmentDto
    from mcp_servers.edms.edms_adapter.models.document.card import DocumentDto


class ContractVersionInfoDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор версии договора")] = None
    organization_id: str | None = None
    document_id: Annotated[UUID | None, Field(description="Идентификатор договора")] = None
    document_org_id: str | None = None
    version_number: Annotated[int | None, Field(description="Номер версии договора")] = None
    create_date: Annotated[datetime | None, Field(description="Дата создания договора")] = None
    attachments: list[ContractVersionAttachmentDto] | None = None
    file_name: Annotated[str | None, Field(description="Имя файла договора")] = None


class ContractVersionAttachmentDto(EdmsBaseDto):
    id: UUID | None = None
    attachment: AttachmentDto | None = None
    contract_version_info_id: UUID | None = None
    contract_version_info_org_id: str | None = None
    create_date: datetime | None = None


class ContractControlPointDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    sequence: int | None = None
    number: str | None = None
    status: ContractControlPointStatus | None = None
    description: str | None = None
    create_date: datetime | None = None
    deadline: datetime | None = None
    responsible_employees: list[ContractControlPointResponsibleDto] | None = None
    responsible_contractor: str | None = None
    execution_contract: DocumentDto | None = None
    execution_date: datetime | None = None
    document_id: UUID | None = None
    document_organization_id: str | None = None
    comment: str | None = None
    attachments: list[ContractControlPointAttachmentDto] | None = None
    document_links: list[ContractControlPointLinkDto] | None = None


class ContractControlPointAttachmentDto(EdmsBaseDto):
    id: UUID | None = None
    attachment: AttachmentDto | None = None
    contract_control_point_id: UUID | None = None
    contract_control_point_org_id: str | None = None
    contract_control_point: ContractControlPointDto | None = None
    create_date: datetime | None = None


class ContractControlPointLinkDto(EdmsBaseDto):
    id: UUID | None = None
    contract_control_point_id: UUID | None = None
    doc_link_id: UUID | None = None
    doc_link: DocumentDto | None = None
    type: DocumentLinkType | None = None


class ContractControlPointResponsibleDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    contract_control_point_id: UUID | None = None
    contract_control_point_org_id: str | None = None
    user: UserInfoDto | None = None
    completed: bool = False
    create_date: datetime | None = None


class ControlPointMainFields(EdmsBaseDto):
    description: str | None = None
    number: str | None = None
    deadline: datetime | None = None
    responsible_contractor: str | None = None
    responsible_employees_add_ids: list[UUID] | None = None
    responsible_employees_del_ids: list[UUID] | None = None


class ControlPointRevisionRequest(EdmsBaseDto):
    revision_comment: str | None = None


class ContractControlPointFilter(EdmsBaseDto):
    search: str | None = None
    status: bool | None = None
    includes: list[str] | None = None


class ControlPointWithPermission(EdmsBaseDto):
    point: ContractControlPointDto
    permission: list[object]
