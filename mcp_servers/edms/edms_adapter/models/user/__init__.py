# mcp_servers/edms/edms_adapter/models/user

"""User / current-user wire models."""

from __future__ import annotations

from .current import CurrentUser, CurrentUserWire, GrantedAuthorityWire

__all__ = [
    "CurrentUser",
    "CurrentUserWire",
    "GrantedAuthorityWire",
]
