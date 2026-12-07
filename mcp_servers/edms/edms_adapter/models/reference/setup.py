from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import ReminderType, WorkDaysRoundPolicy
from mcp_servers.edms.edms_adapter.models.reference.geo import CountryDto
from mcp_servers.edms.edms_adapter.models.reference.subscriber import SubscriberDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document import DocumentProfileDto
    from mcp_servers.edms.edms_adapter.models.employee import EmployeeDto, GroupDto


class RemindersRulesDto(EdmsBaseDto):
    id: ReminderType | None = None
    organization_id: str | None = None
    cron: str | None = None
    plain_date: datetime | None = None
    days: int | None = None
    active: bool | None = None
    subject: str | None = None
    text: str | None = None
    ignore_weekends: bool | None = None


class ControlTypeRequest(EdmsBaseDto):
    id: UUID | None = None
    name: str = Field(..., description="Наименование типа контроля")
    short_name: str = Field(..., description="Краткое наименование")
    term: int = Field(..., description="Срок контроля (дней)")
    active: bool = True
    employees: list[UUID] = Field(..., min_length=1)


class GeneralSetupDto(EdmsBaseDto):
    organization_id: str | None = None
    organization_name: str | None = None
    country_id: UUID | None = None
    country: CountryDto | None = None
    profile_id: UUID | None = None
    profile: DocumentProfileDto | None = None
    aismv_profile_id: UUID | None = None
    aismv_profile: DocumentProfileDto | None = None
    employee_id: UUID | None = None
    employee: EmployeeDto | None = None
    aismv_author_employee_id: UUID | None = None
    aismv_author: EmployeeDto | None = None
    aismv_appeal_author_employee_id: UUID | None = None
    aismv_appeal_author: EmployeeDto | None = None
    group_id: UUID | None = None
    group_organization_id: str | None = None
    group: GroupDto | None = None
    subscriber: SubscriberDto | None = None
    subscriber_id: UUID | None = None
    class_doc: str | None = Field(None, description="Унифицированный код")
    object_type: str | None = Field(None, description="Вид по таблице 2 ОКБ")
    aismv_appeal_profile_id: UUID | None = None
    aismv_appeal_profile: DocumentProfileDto | None = None
    attachment_sign: object | None = None
    disable_signed_fil_edit: bool | None = None
    enable_remove_draft_docs: bool | None = None
    days_to_keep_draft_docs: int | None = None
    execution_date_round_policy: WorkDaysRoundPolicy = WorkDaysRoundPolicy.DOWN
    default_process_date_round_policy: WorkDaysRoundPolicy = WorkDaysRoundPolicy.DOWN
    work_day_start: str | None = None  # LocalTime in Java
    work_day_end: str | None = None
    organization_employee_id: UUID | None = None
    organization_employee: EmployeeDto | None = None
