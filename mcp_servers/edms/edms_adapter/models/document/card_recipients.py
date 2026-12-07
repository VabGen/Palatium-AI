from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import EmployeeDto
from mcp_servers.edms.edms_adapter.models.reference import DeliveryMethodDto, SubscriberDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.correspondents import CorrespondentDto


class DocumentRecipientDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор адресата документа")] = None
    document_id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    name: Annotated[str | None, Field(description="Наименование адресата")] = None
    status: str | None = None
    sender: Annotated[EmployeeDto | None, Field(description="Отправитель", alias="from")] = None
    sender_id: Annotated[UUID | None, Field(description="ИД отправителя", alias="fromId")] = None
    date_send: Annotated[datetime | None, Field(description="Дата отправки")] = None
    to_people: Annotated[str | None, Field(description="Кому отправить")] = None
    delivered: Annotated[bool | None, Field(description="Признак доставки")] = None
    system: Annotated[bool | None, Field(description="Признак отправлено ли системой")] = None
    subscriber_id: Annotated[UUID | None, Field(description="Идентификатор адресата СМДО")] = None
    delivery_method_id: Annotated[int | None, Field(description="Идентификатор способа доставки")] = None
    delivery_method: Annotated[DeliveryMethodDto | None, Field(description="Способ доставки")] = None
    correspondent: CorrespondentDto | None = None
    subscriber: SubscriberDto | None = None
    correspondent_id: UUID | None = None
    type: str | None = None
    lock: bool | None = None
    aismv_package_type: str | None = None
    aismv_current_delivery_id: UUID | None = None
    aismv_router_accept: bool | None = None
    aismv_abonent_accept: bool | None = None
    aismv_router_error: bool | None = None
    aismv_abobent_accept_ack: bool | None = None
    aismv_abonent_accept_error: bool | None = None
    aismv_abonent_reg_ack: bool | None = None
    aismb_abonent_reg_reject: bool | None = None
    unp: str | None = None
    sign_date: Annotated[datetime | None, Field(description="Договор подписан контрогентом")] = None
    contract_number: Annotated[str | None, Field(description="Договор номер контракта контрагента")] = None


class DocumentUserColorDto(EdmsBaseDto):
    id: UUID | None = None
    document_id: UUID | None = None
    document_org_id: str | None = None
    color: str | None = None


class DocumentUserPropsDto(EdmsBaseDto):
    document_id: UUID | None = None
    employee_id: UUID | None = None
    create_task_count: int | None = None
    create_task_executed_count: int | None = None
