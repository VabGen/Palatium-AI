# mcp_servers/edms/edms_adapter/directories/specs/__init__.py

"""Category packages of DirectorySpec rows."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.specs.aismv import SPECS as AISMV_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.appeals import SPECS as APPEALS_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.archive import SPECS as ARCHIVE_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.contracts import SPECS as CONTRACTS_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.informational import SPECS as INFORMATIONAL_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.org import SPECS as ORG_SPECS
from mcp_servers.edms.edms_adapter.directories.specs.setup import SPECS as SETUP_SPECS
from mcp_servers.edms.edms_adapter.directories.types import DirectorySpec

ALL_SPECS: tuple[DirectorySpec, ...] = (
    *INFORMATIONAL_SPECS,
    *ORG_SPECS,
    *APPEALS_SPECS,
    *CONTRACTS_SPECS,
    *AISMV_SPECS,
    *ARCHIVE_SPECS,
    *SETUP_SPECS,
)

__all__ = ["ALL_SPECS"]
