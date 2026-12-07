# mcp_servers/edms/edms_adapter/models/common

"""Shared SED helpers: WireDto, EdmsBaseDto, page/slice envelopes."""

from __future__ import annotations

from .base import EdmsBaseDto, SliceDto, SpringPage, SpringSlice, WireDto

__all__ = [
    "EdmsBaseDto",
    "SliceDto",
    "SpringPage",
    "SpringSlice",
    "WireDto",
]
