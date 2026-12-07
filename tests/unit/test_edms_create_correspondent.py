# tests/unit/test_edms_create_correspondent.py

"""HITL write: create_correspondent — stub_noop, live 2xx, idempotency."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import CORRESPONDENT_CREATE_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.create_correspondent import create_correspondent
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_CREATE_CORRESPONDENT_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
)


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    CORRESPONDENT_CREATE_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_create_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await create_correspondent(name="ООО Ромашка", code="ROM")
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["stub"] is True


@pytest.mark.asyncio()
async def test_stub_create_forbidden_sentinel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await create_correspondent(name="X", code="__forbidden__")
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"


@pytest.mark.asyncio()
async def test_live_create_success_and_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        assert request.method == "POST"
        assert request.url.path == "/api/correspondent/v2"
        posts += 1
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(
            200,
            json={"id": "corr-new-1", "name": "ООО Ромашка", "code": "ROM", "type": "NORMAL"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await create_correspondent(name="ООО Ромашка", code="ROM", address="ул. 1")
    await client.aclose()
    assert result["status"] == "created"
    assert result["effect_applied"] is True
    assert result["correspondent_id"] == "corr-new-1"
    assert posts == 1
    corr = bodies[0]["correspondent"]
    assert isinstance(corr, dict)
    assert corr["name"] == "ООО Ромашка"
    assert corr["code"] == "ROM"
    assert corr["type"] == "NORMAL"
    assert corr["address"] == "ул. 1"


@pytest.mark.asyncio()
async def test_live_create_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal posts
        posts += 1
        return httpx.Response(200, json={"id": "corr-1", "name": "A", "code": "A1"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await create_correspondent(name="A", code="A1", idempotency_key="card-9")
        second = await create_correspondent(name="A", code="A1", idempotency_key="card-9")
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert posts == 1


def test_host_pin_requires_hitl_not_irreversible() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="create_correspondent",
            description="Create",
            inputSchema=EDMS_CREATE_CORRESPONDENT_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is False
    assert requires_interrupt_before_call(pin.side_effect, pin=pin) is True


def test_prefer_create_correspondent_phrase() -> None:
    tools = {"create_correspondent", "search_directory", "search_documents", "archive_document"}
    assert prefer_edms_tool_name("Создай контрагента ООО Ромашка", tools) == "create_correspondent"
    assert prefer_edms_tool_name("Найди контрагента ООО Ромашка в справочнике", tools) == "search_directory"
