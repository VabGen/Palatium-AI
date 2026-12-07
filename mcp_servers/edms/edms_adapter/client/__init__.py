# mcp_servers/edms/edms_adapter/client

"""HTTP clients for Канцлер NEXT (JavaEdms SoT)."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport

__all__ = [
    "DocumentsClient",
    "EdmsClientError",
    "EdmsTransport",
    "EmployeesClient",
]
