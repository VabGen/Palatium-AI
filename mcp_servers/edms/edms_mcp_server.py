# mcp_servers/edms/edms_mcp_server.py

"""Stable uvicorn/compose entrypoint for EDMS MCP (W5 cutover complete).

``MCP_MODULE=mcp_servers.edms.edms_mcp_server`` stays the public module path.
Implementation is only ``edms_adapter`` — do not add SED scenarios here (092).
"""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.server import app, mcp

__all__ = ["app", "mcp"]
