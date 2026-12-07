# mcp_servers/edms/edms_adapter/models/enums/document_status.py

"""Known DocumentStatus enum names — wire field stays ``str`` (unknown values allowed)."""

from __future__ import annotations

# edms/services/document/model/DocumentStatus.java:8-152 (enum constants, not RU labels)
DOCUMENT_STATUS_KNOWN: frozenset[str] = frozenset(
    {
        "DRAFT",
        "NEW",
        "STATEMENT",
        "APPROVED",
        "SIGNING",
        "SIGNED",
        "AGREEMENT",
        "AGREED",
        "REVIEW",
        "REVIEWED",
        "REGISTRATION",
        "REGISTERED",
        "EXECUTION",
        "EXECUTED",
        "DISPATCH",
        "SENT",
        "REJECT",
        "CANCEL",
        "PREPARATION",
        "PAPERWORK",
        "FORMALIZED",
        "ACCEPTANCE",
        "ACCEPTED",
        "CONTRACT_EXECUTION",
        "CONTRACT_CLOSED",
        "ARCHIVE",
        "DELETED",
        "ALL",
    }
)
