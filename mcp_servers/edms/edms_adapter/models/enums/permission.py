# mcp_servers/edms/edms_adapter/models/enums/permission.py

"""W1 authority strings from security enum (not dao entity)."""

from __future__ import annotations

from typing import Final

# SoT: edms/security/model/Permission.java (GrantedAuthority enum).
# dao/entity/Permission.java is a JPA entity table ``permission`` — different type.
PERMISSION_UPDATE_DOCUMENT_IN_ARCHIVE_VIEW: Final = "UPDATE_DOCUMENT_IN_ARCHIVE_VIEW"
PERMISSION_READ_EMPLOYEE: Final = "READ_EMPLOYEE"
PERMISSION_READ_ALL_ORGANIZATION_DOCUMENT: Final = "READ_ALL_ORGANIZATION_DOCUMENT"

W1_PERMISSIONS: frozenset[str] = frozenset(
    {
        PERMISSION_UPDATE_DOCUMENT_IN_ARCHIVE_VIEW,
        PERMISSION_READ_EMPLOYEE,
        PERMISSION_READ_ALL_ORGANIZATION_DOCUMENT,
    }
)
