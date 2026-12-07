"""Employee / org / access-grief domain DTOs."""

from __future__ import annotations

import warnings

from mcp_servers.edms.edms_adapter.models.common.base import SliceDto as SliceDto
from mcp_servers.edms.edms_adapter.models.employee.access_grief import (
    AccessGriefDto,
    AccessGriefFilter,
    AccessGriefRequest,
    EmployeeAccessGriefDto,
)
from mcp_servers.edms.edms_adapter.models.employee.org import (
    DepartmentDto,
    DepartmentEmployeeNomenclatureDto,
    DepartmentFilter,
    DeputyLeaderDepartmentDto,
    EmployeeDto,
    GroupDto,
    MiniUserInfoDto,
    UserInfoDto,
)
from mcp_servers.edms.edms_adapter.models.employee.posts_roles import (
    PostDto,
    PostRequest,
    RoleDto,
)
from mcp_servers.edms.edms_adapter.models.employee.requests import (
    BasicSearchEmployeeRequest,
    EmployeeAddRequest,
    EmployeeApi,
    EmployeeFilter,
    EmployeeFilterInclude,
    EmployeeRequest,
    EmployeeUpdateRequest,
)
from mcp_servers.edms.edms_adapter.models.employee.session import (
    CurrentUserDto,
    EmployeeIoDto,
    EmployeeIoRequest,
    ScanSettingJsonB,
    SecretaryRequest,
    UserLoginHistoryEntryDto,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    TaskStatus as TaskStatus,
    TaskType as TaskType,
)
from mcp_servers.edms.edms_adapter.models.reference import CountryDto, OrgDto

from .hit import EmployeeHit, EmployeeHitWire

_REBUILD_MODELS: tuple[type, ...] = (
    PostDto,
    PostRequest,
    RoleDto,
    AccessGriefDto,
    AccessGriefRequest,
    AccessGriefFilter,
    EmployeeAccessGriefDto,
    MiniUserInfoDto,
    EmployeeDto,
    UserInfoDto,
    DeputyLeaderDepartmentDto,
    DepartmentEmployeeNomenclatureDto,
    DepartmentDto,
    GroupDto,
    DepartmentFilter,
    EmployeeIoDto,
    SecretaryRequest,
    EmployeeIoRequest,
    ScanSettingJsonB,
    CurrentUserDto,
    UserLoginHistoryEntryDto,
    EmployeeRequest,
    EmployeeAddRequest,
    EmployeeUpdateRequest,
    BasicSearchEmployeeRequest,
    EmployeeFilter,
    EmployeeApi,
)

_types_namespace: dict[str, type] = {cls.__name__: cls for cls in _REBUILD_MODELS}
_types_namespace["EmployeeFilterInclude"] = EmployeeFilterInclude
_types_namespace["CountryDto"] = CountryDto
_types_namespace["OrgDto"] = OrgDto
_incomplete: list[str] = []
for _cls in _REBUILD_MODELS:
    rebuilt = _cls.model_rebuild(_types_namespace=_types_namespace, raise_errors=False)
    if rebuilt is False:
        _incomplete.append(_cls.__name__)
if _incomplete:
    warnings.warn(
        "employee model_rebuild incomplete for: " + ", ".join(sorted(_incomplete)),
        stacklevel=1,
    )
del _incomplete, _cls, _types_namespace

__all__ = [
    "AccessGriefDto",
    "AccessGriefFilter",
    "AccessGriefRequest",
    "BasicSearchEmployeeRequest",
    "CurrentUserDto",
    "DepartmentDto",
    "DepartmentEmployeeNomenclatureDto",
    "DepartmentFilter",
    "DeputyLeaderDepartmentDto",
    "EmployeeAccessGriefDto",
    "EmployeeAddRequest",
    "EmployeeApi",
    "EmployeeDto",
    "EmployeeFilter",
    "EmployeeFilterInclude",
    "EmployeeHit",
    "EmployeeHitWire",
    "EmployeeIoDto",
    "EmployeeIoRequest",
    "EmployeeRequest",
    "EmployeeUpdateRequest",
    "GroupDto",
    "MiniUserInfoDto",
    "PostDto",
    "PostRequest",
    "RoleDto",
    "ScanSettingJsonB",
    "SecretaryRequest",
    "SliceDto",
    "TaskStatus",
    "TaskType",
    "UserInfoDto",
    "UserLoginHistoryEntryDto",
]
