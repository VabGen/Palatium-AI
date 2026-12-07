# mcp_servers/edms/edms_adapter/directories/registry.py

"""Immutable registry of SED directory catalogs."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.specs import ALL_SPECS
from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

ALL_DIRECTORIES: tuple[DirectorySpec, ...] = ALL_SPECS

_BY_ID: dict[DirectoryId, DirectorySpec] = {spec.id: spec for spec in ALL_DIRECTORIES}

if len(_BY_ID) != len(ALL_DIRECTORIES):
    raise RuntimeError("duplicate DirectoryId in directory registry")

# Fail closed: every enum member must have a spec (no silent gaps).
_missing = [member for member in DirectoryId if member not in _BY_ID]
if _missing:
    raise RuntimeError(f"DirectoryId without DirectorySpec: {[m.value for m in _missing]}")


def by_id(directory_id: str | DirectoryId) -> DirectorySpec | None:
    """Resolve catalog id; unknown → None."""
    if isinstance(directory_id, DirectoryId):
        return _BY_ID.get(directory_id)
    key = directory_id.strip()
    try:
        return _BY_ID.get(DirectoryId(key))
    except ValueError:
        return None


def list_specs(*, category: str | None = None) -> tuple[DirectorySpec, ...]:
    """Filter catalog rows by optional category string."""
    if not category or not category.strip():
        return ALL_DIRECTORIES
    raw = category.strip().lower()
    try:
        cat = DirectoryCategory(raw)
    except ValueError:
        return ()
    return tuple(spec for spec in ALL_DIRECTORIES if spec.category is cat)


def allowed_directory_ids() -> tuple[str, ...]:
    """Sorted ids for error hints."""
    return tuple(sorted(spec.id.value for spec in ALL_DIRECTORIES))


__all__ = [
    "ALL_DIRECTORIES",
    "allowed_directory_ids",
    "by_id",
    "list_specs",
]
