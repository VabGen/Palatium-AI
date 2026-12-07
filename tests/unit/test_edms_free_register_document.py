# tests/unit/test_edms_free_register_document.py

"""HITL write: free_register_document — stub_noop, live free-registration, idempotency."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import DOCUMENT_FREE_REGISTER_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.free_register_document import free_register_document
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_FREE_REGISTER_DOCUMENT_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
    schema_fingerprint,
)

_DOC = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_PROC = "11111111-2222-3333-4444-555555555555"
_EMP = "99999999-8888-7777-6666-555555555555"
_REG_NUM = "12/34"
_REG_DATE = "2026-03-12T10:00:00Z"
_FORBIDDEN = "__forbidden__"
_MISSING = "__missing__"


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    DOCUMENT_FREE_REGISTER_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_free_register_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await free_register_document(
        document_id=_DOC,
        reg_num=_REG_NUM,
        reg_date=_REG_DATE,
    )
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False


@pytest.mark.asyncio()
async def test_stub_free_register_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await free_register_document(
        document_id=_FORBIDDEN,
        reg_num=_REG_NUM,
        reg_date=_REG_DATE,
    )
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"
    missing = await free_register_document(
        document_id=_MISSING,
        reg_num=_REG_NUM,
        reg_date=_REG_DATE,
    )
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"


@pytest.mark.asyncio()
async def test_stub_requires_reg_num(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="reg_num"):
        await free_register_document(document_id=_DOC, reg_date=_REG_DATE)


@pytest.mark.asyncio()
async def test_live_free_register_posts_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.method == "GET" and request.url.path == f"/api/document/{_DOC}":
            return httpx.Response(200, json={"id": _DOC, "regNumber": _REG_NUM})
        assert request.method == "POST"
        assert request.url.path == f"/api/document/{_DOC}/process/{_PROC}/free-registration"
        posts += 1
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await free_register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
            reg_num=_REG_NUM,
            reg_date=_REG_DATE,
        )
    await client.aclose()
    assert result["status"] == "free_registered"
    assert result["effect_applied"] is True
    assert result["reg_number"] == _REG_NUM
    assert posts == 1
    assert bodies[0]["regNum"] == _REG_NUM
    assert bodies[0]["regDate"] == _REG_DATE
    assert bodies[0]["useReserveRegNum"] is False
    assert bodies[0]["ignoreErrors"] is False


@pytest.mark.asyncio()
async def test_live_free_register_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.method == "GET":
            return httpx.Response(200, json={"id": _DOC, "regNumber": _REG_NUM})
        posts += 1
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await free_register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
            reg_num=_REG_NUM,
            reg_date=_REG_DATE,
            idempotency_key="card-free-1",
        )
        second = await free_register_document(
            document_id=_DOC,
            process_id=_PROC,
            employee_id=_EMP,
            reg_num=_REG_NUM,
            reg_date=_REG_DATE,
            idempotency_key="card-free-1",
        )
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert posts == 1


def test_free_register_host_pin() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="free_register_document",
            description="x",
            inputSchema=EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is True
    assert requires_interrupt_before_call("write", pin=pin) is True
    assert pin.schema_fingerprint == schema_fingerprint(EDMS_FREE_REGISTER_DOCUMENT_SCHEMA)


def test_prefer_free_register_over_register() -> None:
    tools = {"free_register_document", "register_document", "get_document"}
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert prefer_edms_tool_name(f"Зарегистрируй документ {uuid} произвольным номером", tools) == "free_register_document"
    assert prefer_edms_tool_name(f"Зарегистрируй документ {uuid}", tools) == "register_document"
