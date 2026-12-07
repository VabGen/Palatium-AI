# tests/unit/test_edms_register_document.py

"""HITL write: register_document — stub_noop, live process registration, idempotency."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import DOCUMENT_REGISTER_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.register_document import register_document
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_REGISTER_DOCUMENT_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
    schema_fingerprint,
)

_DOC = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_PROC = "11111111-2222-3333-4444-555555555555"
_EMP = "99999999-8888-7777-6666-555555555555"
_FORBIDDEN = "__forbidden__"
_MISSING = "__missing__"


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    DOCUMENT_REGISTER_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_register_document_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await register_document(document_id=_DOC)
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["stub"] is True


@pytest.mark.asyncio()
async def test_stub_register_document_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await register_document(document_id=_FORBIDDEN)
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"
    missing = await register_document(document_id=_MISSING)
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"


@pytest.mark.asyncio()
async def test_live_register_posts_process_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.method == "GET" and request.url.path == f"/api/document/{_DOC}":
            return httpx.Response(200, json={"id": _DOC, "regNumber": "12-34"})
        assert request.method == "POST"
        assert request.url.path == f"/api/document/{_DOC}/process/{_PROC}/registration"
        posts += 1
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
        )
    await client.aclose()
    assert result["status"] == "registered"
    assert result["effect_applied"] is True
    assert result["reg_number"] == "12-34"
    assert posts == 1
    assert bodies[0]["employeeId"] == _EMP
    assert bodies[0]["ignoreErrors"] is False


@pytest.mark.asyncio()
async def test_live_register_resolves_me_and_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        path = request.url.path
        if request.method == "GET" and path == "/api/employee/me":
            return httpx.Response(200, json={"id": _EMP, "lastName": "Иванов"})
        if request.method == "GET" and path == f"/api/document/{_DOC}/process":
            return httpx.Response(200, json={"id": _PROC, "documentId": _DOC})
        if request.method == "GET" and path == f"/api/document/{_DOC}":
            return httpx.Response(200, json={"id": _DOC, "regNumber": "99"})
        assert request.method == "POST"
        assert path == f"/api/document/{_DOC}/process/{_PROC}/registration"
        body = json.loads(request.content.decode())
        assert body["employeeId"] == _EMP
        posts += 1
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await register_document(document_id=_DOC)
    await client.aclose()
    assert result["status"] == "registered"
    assert result["employee_id"] == _EMP
    assert result["process_id"] == _PROC
    assert posts == 1


@pytest.mark.asyncio()
async def test_live_register_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.method == "GET":
            return httpx.Response(200, json={"id": _DOC, "regNumber": "1"})
        posts += 1
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
            idempotency_key="card-reg-1",
        )
        second = await register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
            idempotency_key="card-reg-1",
        )
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert posts == 1


def test_register_document_host_pin() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="register_document",
            description="x",
            inputSchema=EDMS_REGISTER_DOCUMENT_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is True
    assert pin.side_effect == "write"
    assert requires_interrupt_before_call("write", pin=pin) is True
    assert pin.schema_fingerprint == schema_fingerprint(EDMS_REGISTER_DOCUMENT_SCHEMA)


def test_prefer_register_document_phrase() -> None:
    tools = {
        "register_document",
        "archive_document",
        "create_document",
        "get_document",
    }
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert prefer_edms_tool_name(f"Зарегистрируй документ {uuid}", tools) == "register_document"
    assert prefer_edms_tool_name(f"Убери документ {uuid} в архив", tools) == "archive_document"
