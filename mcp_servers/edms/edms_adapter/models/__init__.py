# mcp_servers/edms/edms_adapter/models

"""SED models for the EDMS MCP adapter.

Architecture:
- ``document`` / ``employee`` / ``enums`` / ``reference`` — ported junior domain DTOs
  (imports rewritten to this package; SoT for field names still JavaEdms).
- W1 wire-subset modules remain: ``document/card_short``, ``document/hit``,
  ``employee/hit``, ``user/current``, ``enums/doc_archive`` …
- ``common.base`` — ``WireDto`` + ``EdmsBaseDto``.
- Host tool I/O SoT stays in ``palatium_ai.domain.mcp.external_schemas``.
- Field map (W1): ``docs/EDMS_DTO_FIELD_MAP.md``.
"""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.models.common import (
    EdmsBaseDto,
    SliceDto,
    SpringPage,
    WireDto,
)
from mcp_servers.edms.edms_adapter.models.document.archive_request import DocumentArchiveRequest
from mcp_servers.edms.edms_adapter.models.document.card_short import DocumentCard, DocumentCardWire
from mcp_servers.edms.edms_adapter.models.document.hit import DocumentHit, DocumentHitWire
from mcp_servers.edms.edms_adapter.models.document.search_envelope import SearchEnvelope
from mcp_servers.edms.edms_adapter.models.employee.hit import EmployeeHit, EmployeeHitWire
from mcp_servers.edms.edms_adapter.models.enums.doc_archive import (
    DOC_ARCHIVE_STATUS_VALUES,
    DocArchiveStatus,
)
from mcp_servers.edms.edms_adapter.models.enums.document_category import (
    DOCUMENT_CATEGORY_VALUES,
    DocumentCategory,
)
from mcp_servers.edms.edms_adapter.models.enums.document_status import DOCUMENT_STATUS_KNOWN
from mcp_servers.edms.edms_adapter.models.enums.permission import (
    PERMISSION_READ_ALL_ORGANIZATION_DOCUMENT,
    PERMISSION_READ_EMPLOYEE,
    PERMISSION_UPDATE_DOCUMENT_IN_ARCHIVE_VIEW,
    W1_PERMISSIONS,
)
from mcp_servers.edms.edms_adapter.models.org import DepartmentWire
from mcp_servers.edms.edms_adapter.models.user import (
    CurrentUser,
    CurrentUserWire,
    GrantedAuthorityWire,
)

__all__ = [
    "DOCUMENT_CATEGORY_VALUES",
    "DOCUMENT_STATUS_KNOWN",
    "DOC_ARCHIVE_STATUS_VALUES",
    "PERMISSION_READ_ALL_ORGANIZATION_DOCUMENT",
    "PERMISSION_READ_EMPLOYEE",
    "PERMISSION_UPDATE_DOCUMENT_IN_ARCHIVE_VIEW",
    "W1_PERMISSIONS",
    "CurrentUser",
    "CurrentUserWire",
    "DepartmentWire",
    "DocArchiveStatus",
    "DocumentArchiveRequest",
    "DocumentCard",
    "DocumentCardWire",
    "DocumentCategory",
    "DocumentHit",
    "DocumentHitWire",
    "EdmsBaseDto",
    "EmployeeHit",
    "EmployeeHitWire",
    "GrantedAuthorityWire",
    "SearchEnvelope",
    "SliceDto",
    "SpringPage",
    "WireDto",
]
