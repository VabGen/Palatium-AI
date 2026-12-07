# mcp_servers/edms/edms_adapter/models/org/department.py

"""Department nest on EmployeeDto (search hits)."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto


class DepartmentWire(WireDto):
    """Subset of ``DepartmentDto`` — ``name`` used by employee search hits."""

    id: UUID | str | None = None
    name: str | None = None
    department_name: str | None = Field(
        default=None,
        validation_alias="departmentName",
    )
