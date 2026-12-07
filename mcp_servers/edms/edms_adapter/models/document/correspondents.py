from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import DepartmentDto
from mcp_servers.edms.edms_adapter.models.enums import CorrespondentType
from mcp_servers.edms.edms_adapter.models.reference import (
    CountryDto,
    DeliveryMethodDto,
    GeneralSetupDto,
    SubscriberDto,
)


class CorrespondentDto(EdmsBaseDto):
    id: UUID | None = None
    external_id: str | None = None
    organization_id: str | None = None
    name: str | None = None
    delivery_method_id: int | None = None
    delivery_method: DeliveryMethodDto | None = None
    address: str | None = None
    postfix: str | None = None
    country: CountryDto | None = None
    country_id: UUID | None = None
    city_id: UUID | None = None
    city_name: str | None = None
    region_id: UUID | None = None
    region_name: str | None = None
    district_id: UUID | None = None
    district_name: str | None = None
    code: str = Field(..., description="Код")
    state_organ: bool | None = None
    postcode: str | None = None
    phone: str | None = None
    mail: str | None = None
    active: bool | None = None
    type: CorrespondentType | None = None
    deleted: bool | None = None
    department: DepartmentDto | None = None
    department_id: UUID | None = None
    setup: GeneralSetupDto | None = None
    setup_id: str | None = None
    subscriber_id: UUID | None = None
    subscriber: SubscriberDto | None = None
    employee_ids: list[UUID] | None = None
    create_date: datetime | None = None


class CorrespondentGroupDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    name: str | None = None
    active: bool | None = None
    deleted: bool | None = None
    create_date: datetime | None = None


class IntermediateCorrespondentDto(EdmsBaseDto):
    id: UUID | None = None
    correspondent_id: UUID | None = None
    correspondent_org_id: str | None = None
    correspondent: CorrespondentDto | None = None
    correspondent_group_id: UUID | None = None
    correspondent_group_org_id: str | None = None
    correspondent_group: CorrespondentGroupDto | None = None


class CorrespondentRequest(EdmsBaseDto):
    id: UUID | None = None
    name: str
    delivery_method_id: int | None = None
    address: str | None = None
    postfix: str | None = None
    country_id: UUID | None = None
    city_id: UUID | None = None
    region_id: UUID | None = None
    district_id: UUID | None = None
    code: str
    state_organ: bool | None = None
    postcode: str | None = None
    phone: str | None = None
    mail: str | None = None
    active: bool = True
    type: CorrespondentType = CorrespondentType.NORMAL


class CorrespondentAddRequest(EdmsBaseDto):
    correspondent: CorrespondentRequest
    contact_face_add: list[UUID] | None = None


class CorrespondentUpdateRequest(EdmsBaseDto):
    correspondent: CorrespondentRequest
    contact_face_add: list[UUID] | None = None
    contact_face_delete: list[UUID] | None = None


class CorrespondentGroupRequest(EdmsBaseDto):
    id: UUID | None = None
    name: str
    active: bool = True


class CorrespondentGroupAddRequest(EdmsBaseDto):
    correspondent_group: CorrespondentGroupRequest


class CorrespondentGroupUpdateRequest(EdmsBaseDto):
    correspondent_group: CorrespondentGroupRequest
    correspondent_add: set[UUID] | None = None
    correspondent_delete: list[UUID] | None = None


class IntermediateCorrespondentRequest(EdmsBaseDto):
    id: UUID  # groupId
    ids: list[UUID]  # correspondentIds
