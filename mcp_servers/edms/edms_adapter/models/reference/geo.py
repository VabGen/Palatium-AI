from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto


class CityHierarchyDto(EdmsBaseDto):
    id: UUID | None = None
    name: str | None = None
    district_id: UUID | None = None
    district_name: str | None = None
    region_id: UUID | None = None
    region_name: str | None = None


class CountryDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="Идентификатор страны")
    code: int | None = Field(None, ge=1, le=999, description="Цифровой код страны")
    short_name: str | None = Field(None, description="Краткое наименование страны")
    full_name: str | None = Field(None, description="Полное наименование страны")
    alpha_code_two: str | None = None
    alpha_code_three: str | None = None
    active: bool | None = None
    create_date: datetime | None = None


class RegionDto(EdmsBaseDto):
    id: UUID | None = None
    name_region: str | None = None
    code_region: int | None = None
    active: bool | None = None
    create_date: datetime | None = None


class DistrictDto(EdmsBaseDto):
    id: UUID | None = None
    name_district: str | None = None
    code_district: int | None = None
    region_id: UUID | None = None
    region: RegionDto | None = None
    active: bool | None = None
    create_date: datetime | None = None


class CityDto(EdmsBaseDto):
    id: UUID | None = None
    name_city: str | None = None
    code_city: int | None = None
    district_id: UUID | None = None
    district: DistrictDto | None = None
    active: bool | None = True
    create_date: datetime | None = None


class CityFilter(EdmsBaseDto):
    search: str | None = None
    active: bool | None = None
    includes: list[str] | None = None
