from __future__ import annotations

from datetime import datetime
from uuid import UUID

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto


class SubscriberDto(EdmsBaseDto):
    id: UUID | None = None
    smdo_code: str | None = None
    end_date: str | None = None
    connection_date: str | None = None
    eas_id: str | None = None
    oais_abonent: bool | None = None
    start_date: str | None = None
    status: str | None = None
    fax: str | None = None
    home: str | None = None
    phone: str | None = None
    subscriber_status: str | None = None
    unp: str | None = None
    corpus: str | None = None
    email: str | None = None
    post_index: str | None = None
    soato: str | None = None
    street: str | None = None
    objid: UUID | None = None
    row_id: str | None = None
    created_on: datetime | None = None
    updated_on: datetime | None = None
    oais_org_id: UUID | None = None
    name: str | None = None
    short_name: str | None = None
    sed_type_id: UUID | None = None
    sed_type_object_id: UUID | None = None
    typesed_row_id: str | None = None
    typesed_value: str | None = None
    create_date: datetime | None = None
    updated_date: datetime | None = None
