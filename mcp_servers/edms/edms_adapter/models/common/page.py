# mcp_servers/edms/edms_adapter/models/common/page.py

"""Re-export slice/page bases (junior SliceDto lives in ``common.base``)."""

from __future__ import annotations

from .base import SliceDto, SpringPage, SpringSlice

__all__ = [
    "SliceDto",
    "SpringPage",
    "SpringSlice",
]
