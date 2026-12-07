# mcp_servers/edms/edms_adapter/models/enums/document_category.py

"""Document category constants (РКК) — closed set from JavaEdms."""

from __future__ import annotations

from typing import Literal

# edms/dao/entity/DocumentCategoryConstants.java:11-53
DocumentCategory = Literal[
    "INTERN",
    "INCOMING",
    "OUTGOING",
    "MEETING",
    "QUESTION",
    "MEETING_QUESTION",
    "APPEAL",
    "CONTRACT",
    "CUSTOM",
]

DOCUMENT_CATEGORY_VALUES: tuple[DocumentCategory, ...] = (
    "INTERN",
    "INCOMING",
    "OUTGOING",
    "MEETING",
    "QUESTION",
    "MEETING_QUESTION",
    "APPEAL",
    "CONTRACT",
    "CUSTOM",
)
