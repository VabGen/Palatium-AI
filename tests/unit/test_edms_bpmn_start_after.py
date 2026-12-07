# tests/unit/test_edms_bpmn_start_after.py

"""HITL write: bpmn_start_after — stub_noop, live PUT start-after, idempotency."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import BPMN_START_AFTER_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.bpmn_start_after import bpmn_start_after
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_BPMN_START_AFTER_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
    schema_fingerprint,
)

_DOC = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_PROC = "11111111-2222-3333-4444-555555555555"
_ACT = "UserTask_1"
_EMP = "99999999-8888-7777-6666-555555555555"
_FORBIDDEN = "__forbidden__"
_MISSING = "__missing__"


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    BPMN_START_AFTER_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_bpmn_start_after_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await bpmn_start_after(document_id=_DOC, activity_id=_ACT)
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["stub"] is True


@pytest.mark.asyncio()
async def test_stub_bpmn_start_after_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await bpmn_start_after(document_id=_FORBIDDEN, activity_id=_ACT)
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"
    missing = await bpmn_start_after(document_id=_MISSING, activity_id=_ACT)
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"


@pytest.mark.asyncio()
async def test_live_bpmn_start_after_puts_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    puts = 0
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal puts
        assert request.method == "PUT"
        assert request.url.path == f"/api/document/{_DOC}/process/{_PROC}/bpmn/start-after"
        puts += 1
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await bpmn_start_after(
            document_id=_DOC,
            process_id=_PROC,
            activity_id=_ACT,
            employee_ids=_EMP,
        )
    await client.aclose()
    assert result["status"] == "bpmn_started_after"
    assert result["effect_applied"] is True
    assert result["activity_id"] == _ACT
    assert puts == 1
    assert bodies[0]["id"] == _ACT
    assert bodies[0]["employees"] == [_EMP]


@pytest.mark.asyncio()
async def test_live_bpmn_start_after_resolves_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    puts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal puts
        path = request.url.path
        if request.method == "GET" and path == f"/api/document/{_DOC}/process":
            return httpx.Response(200, json={"id": _PROC, "documentId": _DOC})
        assert request.method == "PUT"
        assert path == f"/api/document/{_DOC}/process/{_PROC}/bpmn/start-after"
        body = json.loads(request.content.decode())
        assert body == {"id": _ACT}
        puts += 1
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await bpmn_start_after(document_id=_DOC, activity_id=_ACT)
    await client.aclose()
    assert result["status"] == "bpmn_started_after"
    assert result["process_id"] == _PROC
    assert puts == 1


@pytest.mark.asyncio()
async def test_live_bpmn_start_after_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    puts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal puts
        puts += 1
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await bpmn_start_after(
            document_id=_DOC,
            process_id=_PROC,
            activity_id=_ACT,
            idempotency_key="card-bpmn-after-1",
        )
        second = await bpmn_start_after(
            document_id=_DOC,
            process_id=_PROC,
            activity_id=_ACT,
            idempotency_key="card-bpmn-after-1",
        )
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert puts == 1


def test_bpmn_start_after_host_pin() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="bpmn_start_after",
            description="x",
            inputSchema=EDMS_BPMN_START_AFTER_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is True
    assert pin.side_effect == "write"
    assert requires_interrupt_before_call("write", pin=pin) is True
    assert pin.schema_fingerprint == schema_fingerprint(EDMS_BPMN_START_AFTER_SCHEMA)


def test_prefer_bpmn_start_after_over_before() -> None:
    tools = {
        "bpmn_start_after",
        "bpmn_start_before",
        "get_document_process_summary",
        "get_document",
    }
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert prefer_edms_tool_name(f"Запусти документ {uuid} после этапа UserTask_1", tools) == "bpmn_start_after"
    assert prefer_edms_tool_name(f"Верни документ {uuid} на этап UserTask_1", tools) == ("bpmn_start_before")
