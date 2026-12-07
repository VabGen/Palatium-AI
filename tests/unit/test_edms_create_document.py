# tests/unit/test_edms_create_document.py

"""HITL write: create_document — stub_noop, live 2xx draft, idempotency."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import DOCUMENT_CREATE_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.create_document import create_document
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_CREATE_DOCUMENT_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
    schema_fingerprint,
)

_PROFILE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_FORBIDDEN = "00000000-0000-0000-0000-000000000403"
_CORR = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    DOCUMENT_CREATE_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_create_document_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await create_document(profile_id=_PROFILE, short_summary="Письмо")
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["draft"] is True
    assert result["stub"] is True


@pytest.mark.asyncio()
async def test_stub_create_document_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await create_document(profile_id=_FORBIDDEN)
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"


@pytest.mark.asyncio()
async def test_live_create_document_posts_draft_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        assert request.method == "POST"
        assert request.url.path == "/api/document"
        posts += 1
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(
            200,
            json={"document": {"id": "doc-created-1", "shortSummary": "Письмо"}},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await create_document(
            profile_id=_PROFILE,
            short_summary="Письмо",
            correspondent_id=_CORR,
        )
    await client.aclose()
    assert result["status"] == "created"
    assert result["effect_applied"] is True
    assert result["document_id"] == "doc-created-1"
    assert result["draft"] is True
    assert posts == 1
    assert bodies[0]["draft"] is True
    assert bodies[0]["profileId"] == _PROFILE
    assert bodies[0]["correspondentId"] == _CORR
    assert bodies[0]["shortSummary"] == "Письмо"


@pytest.mark.asyncio()
async def test_live_create_document_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal posts
        posts += 1
        return httpx.Response(200, json={"document": {"id": "doc-1"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await create_document(profile_id=_PROFILE, idempotency_key="card-1")
        second = await create_document(profile_id=_PROFILE, idempotency_key="card-1")
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert posts == 1


def test_create_document_host_pin() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="create_document",
            description="x",
            inputSchema=EDMS_CREATE_DOCUMENT_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is False
    assert pin.side_effect == "write"
    assert requires_interrupt_before_call("write", pin=pin) is True
    assert pin.schema_fingerprint == schema_fingerprint(EDMS_CREATE_DOCUMENT_SCHEMA)


def test_prefer_create_document_phrase() -> None:
    tools = {"create_document", "search_directory", "create_correspondent", "archive_document"}
    assert prefer_edms_tool_name("Создай РКК из файла", tools) == "create_document"
    assert prefer_edms_tool_name("Создай контрагента ООО Ромашка", tools) == "create_correspondent"
