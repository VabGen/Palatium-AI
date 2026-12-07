# mcp_servers/edms/edms_adapter/directories/__init__.py

"""SED directory catalogs (reference books) for EDMS MCP."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.registry import (
    ALL_DIRECTORIES,
    allowed_directory_ids,
    by_id,
    list_specs,
)
from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

__all__ = [
    "ALL_DIRECTORIES",
    "DirectoryCategory",
    "DirectoryId",
    "DirectorySpec",
    "allowed_directory_ids",
    "by_id",
    "list_specs",
]
