# mcp_servers/edms/edms_adapter/models/employee/hit.py

"""Employee search hit — element of ``SliceDto<EmployeeDto>`` from POST /api/employee/search."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto
from mcp_servers.edms.edms_adapter.models.org.department import DepartmentWire


class EmployeeHit(WireDto):
    """Wire-subset of ``dto.model.EmployeeDto`` for ``search_employees``."""

    id: UUID | str
    last_name: str | None = Field(default=None, validation_alias="lastName")
    first_name: str | None = Field(default=None, validation_alias="firstName")
    middle_name: str | None = Field(default=None, validation_alias="middleName")
    full_post_name: str | None = Field(default=None, validation_alias="fullPostName")
    department: DepartmentWire | None = None


EmployeeHitWire = EmployeeHit
