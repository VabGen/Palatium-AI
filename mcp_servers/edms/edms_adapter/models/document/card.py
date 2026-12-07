"""Document card / profile DTOs facade."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.models.document.card_document import (
    DocPermissionContainer,
    DocumentDto,
    DocumentPropertiesDto,
    DocumentTypeDto,
    DocumentVersionDto,
    DocumentWithPermissions,
)
from mcp_servers.edms.edms_adapter.models.document.card_profile import (
    DocumentFormDto,
    DocumentFormField,
    DocumentProfileDto,
    ProfileAttachmentDto,
    ProfileContractAttachmentDto,
)
from mcp_servers.edms.edms_adapter.models.document.card_recipients import (
    DocumentRecipientDto,
    DocumentUserColorDto,
    DocumentUserPropsDto,
)

__all__ = [
    "DocPermissionContainer",
    "DocumentDto",
    "DocumentFormDto",
    "DocumentFormField",
    "DocumentProfileDto",
    "DocumentPropertiesDto",
    "DocumentRecipientDto",
    "DocumentTypeDto",
    "DocumentUserColorDto",
    "DocumentUserPropsDto",
    "DocumentVersionDto",
    "DocumentWithPermissions",
    "ProfileAttachmentDto",
    "ProfileContractAttachmentDto",
]
