# tests/unit/test_edms_attach_document_file.py

"""HITL write: attach_document_file — stub_noop, live multipart, idempotency."""

from __future__ import annotations

import base64

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import ATTACHMENT_UPLOAD_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.attach_document_file import attach_document_file
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import EDMS_ATTACH_DOCUMENT_FILE_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
    schema_fingerprint,
)

_DOC = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_FORBIDDEN = "__forbidden__"
_MISSING = "__missing__"
_PAYLOAD = b"hello-sed"
_B64 = base64.b64encode(_PAYLOAD).decode("ascii")


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    ATTACHMENT_UPLOAD_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_attach_document_file_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await attach_document_file(
        document_id=_DOC,
        filename="note.txt",
        content_base64=_B64,
    )
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["stub"] is True
    assert result["document_id"] == _DOC


@pytest.mark.asyncio()
async def test_stub_attach_document_file_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    forbidden = await attach_document_file(
        document_id=_FORBIDDEN,
        filename="note.txt",
        content_base64=_B64,
    )
    assert forbidden["error"] is True
    assert forbidden["code"] == "sed_forbidden"
    missing = await attach_document_file(
        document_id=_MISSING,
        filename="note.txt",
        content_base64=_B64,
    )
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"


@pytest.mark.asyncio()
async def test_stub_attach_rejects_bad_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    bad = await attach_document_file(
        document_id=_DOC,
        filename="note.txt",
        content_base64="%%%not-base64%%%",
    )
    assert bad["error"] is True
    assert bad["code"] == "attachment_base64_invalid"


@pytest.mark.asyncio()
async def test_live_attach_posts_multipart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        assert request.method == "POST"
        assert request.url.path == f"/api/document/{_DOC}/attachment"
        content_type = request.headers.get("content-type", "")
        assert "multipart/form-data" in content_type
        posts += 1
        return httpx.Response(
            200,
            json={"id": "att-1", "originalName": "note.txt"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await attach_document_file(
            document_id=_DOC,
            filename="note.txt",
            content_base64=_B64,
            content_type="text/plain",
        )
    await client.aclose()
    assert result["status"] == "attached"
    assert result["effect_applied"] is True
    assert result["attachment_id"] == "att-1"
    assert posts == 1


@pytest.mark.asyncio()
async def test_live_attach_idempotent_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    posts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal posts
        posts += 1
        return httpx.Response(200, json={"id": "att-1", "originalName": "note.txt"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        first = await attach_document_file(
            document_id=_DOC,
            filename="note.txt",
            content_base64=_B64,
            idempotency_key="card-att-1",
        )
        second = await attach_document_file(
            document_id=_DOC,
            filename="note.txt",
            content_base64=_B64,
            idempotency_key="card-att-1",
        )
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert posts == 1


def test_attach_document_file_host_pin() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="attach_document_file",
            description="x",
            inputSchema=EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is False
    assert pin.side_effect == "write"
    assert requires_interrupt_before_call("write", pin=pin) is True
    assert pin.schema_fingerprint == schema_fingerprint(EDMS_ATTACH_DOCUMENT_FILE_SCHEMA)


def test_prefer_attach_document_file_phrase() -> None:
    tools = {
        "attach_document_file",
        "list_document_attachments",
        "get_document",
        "create_document",
    }
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert prefer_edms_tool_name(f"Прикрепи файл к документу {uuid}", tools) == "attach_document_file"
    assert prefer_edms_tool_name("Создай РКК из файла", tools) == "create_document"
