from __future__ import annotations

from datetime import datetime
from uuid import UUID

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import (
    GroupByStoragePeriod,
    StoragePeriodType,
    YearPostfix,
)


class ArchiveFundDto(EdmsBaseDto):
    id: UUID | None = None
    code: str | None = None
    name: str | None = None
    active: bool | None = None


class NomenclatureShelvingShelveDto(EdmsBaseDto):
    id: UUID | None = None
    fund_id: UUID | None = None
    fund: ArchiveFundDto | None = None
    shelving_name: str | None = None
    shelve_name: str | None = None
    active: bool | None = None


class StoragePeriodDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    group_by_storage_period: GroupByStoragePeriod | None = None
    active: bool | None = None
    create_date: datetime | None = None
    by_staff: bool | None = None
    storage_years: int | None = None
    year_postfix: YearPostfix | None = None
    storage_period_type: StoragePeriodType | None = None
