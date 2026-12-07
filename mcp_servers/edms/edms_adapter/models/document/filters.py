"""Document / profile filter DTOs — facade.

Implementations live in ``filters_enums``, ``document_filter``, and
``profile_filters`` (domain-only; no application imports).
"""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.models.document.document_filter import DocumentFilter
from mcp_servers.edms.edms_adapter.models.document.filters_enums import (
    DocumentFilterInclude,
    DocumentFilterIoOption,
)
from mcp_servers.edms.edms_adapter.models.document.profile_filters import (
    BpmnSearchRequest,
    DocumentProfileFilter,
)

__all__ = [
    "BpmnSearchRequest",
    "DocumentFilter",
    "DocumentFilterInclude",
    "DocumentFilterIoOption",
    "DocumentProfileFilter",
]
