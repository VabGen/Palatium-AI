# mcp_servers/edms/edms_adapter/models/user/current.py

"""CurrentUser wire subset — ``GET api/employee/me``."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import WireDto


class GrantedAuthorityWire(WireDto):
    """Minimal Jackson shape for ``Permission`` / ``GrantedAuthority``."""

    authority: str | None = None


class CurrentUser(WireDto):
    """Wire-subset of ``controller.response.CurrentUser`` for ``get_current_user``."""

    id: UUID | str
    first_name: str | None = Field(default=None, validation_alias="firstName")
    last_name: str | None = Field(default=None, validation_alias="lastName")
    middle_name: str | None = Field(default=None, validation_alias="middleName")
    full_post_name: str | None = Field(default=None, validation_alias="fullPostName")
    department_id: UUID | str | None = Field(default=None, validation_alias="departmentId")
    department_name: str | None = Field(default=None, validation_alias="departmentName")
    # Role UUIDs (CurrentUser.roles) — not authority strings.
    roles: list[UUID | str] | None = None
    authorities: list[GrantedAuthorityWire | str] | None = None


# Back-compat name from earlier stub.
CurrentUserWire = CurrentUser
