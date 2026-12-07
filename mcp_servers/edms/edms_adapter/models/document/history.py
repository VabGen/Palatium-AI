from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto


class DocumentHistoryActorDto(EdmsBaseDto):
    """Lean employee payload from history/v2 (avoid full EmployeeDto nesting)."""

    id: UUID | None = None
    first_name: str | None = None
    last_name: str | None = None
    middle_name: str | None = None


class DocumentHistoryDto(EdmsBaseDto):
    """Document journal row from ``GET /api/document/{id}/history/v2``.

    Matches JavaEdms ``DocumentHistoryDtoV2`` (not the legacy v1 ``actionName`` DTO).
    Employee is intentionally lean — full ``EmployeeDto`` nesting rejects many SPA rows.
    """

    id: UUID | None = None
    document_id: UUID | None = None
    employee_id: UUID | None = None
    employee: DocumentHistoryActorDto | None = None
    create_date: datetime | None = None
    type: str | None = None
    data: object | None = None
    batch_data: object | None = None
    # Legacy v1 fields (``/history``) — kept for callers that still hit v1.
    action_name: str | None = None
    old_value: str | None = None
    new_value: str | None = None


class DocumentRecipientDeliveryHistoryDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор истории доставки")] = None
    create_date: Annotated[datetime | None, Field(description="Дата создания")] = None
    log: Annotated[str | None, Field(description="Информация об изменениях")] = None
    doc_recipient_id: Annotated[UUID | None, Field(description="Идентификатор адресата")] = None
