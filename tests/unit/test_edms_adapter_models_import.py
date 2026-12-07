"""Import-smoke for thin EDMS wire models (no edms_ai_assistant)."""

from __future__ import annotations

import importlib

import pytest

from mcp_servers.edms.edms_adapter.models import (
    CurrentUser,
    DocumentCard,
    DocumentHit,
    EmployeeHit,
    SearchEnvelope,
    SliceDto,
    WireDto,
)
from mcp_servers.edms.edms_adapter.models.common.base import WireDto as WireDtoDirect


def test_models_package_exports_w1_surface() -> None:
    assert WireDto is WireDtoDirect
    assert {CurrentUser, DocumentCard, DocumentHit, EmployeeHit, SearchEnvelope, SliceDto}


@pytest.mark.parametrize(
    "module_name",
    (
        "mcp_servers.edms.edms_adapter.models",
        "mcp_servers.edms.edms_adapter.models.common",
        "mcp_servers.edms.edms_adapter.models.document",
        "mcp_servers.edms.edms_adapter.models.employee",
        "mcp_servers.edms.edms_adapter.models.user",
        "mcp_servers.edms.edms_adapter.models.org",
        "mcp_servers.edms.edms_adapter.models.attachment",
        "mcp_servers.edms.edms_adapter.models.enums",
    ),
)
def test_subpackages_import_without_junior(module_name: str) -> None:
    mod = importlib.import_module(module_name)
    assert mod is not None
    assert "edms_ai_assistant" not in getattr(mod, "__file__", "")
