# tests/unit/test_edms_adapter_w3_write_path.py

"""W3: archive write — never fake success, idempotency, deny paths."""

from __future__ import annotations

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_FORBIDDEN_DOCUMENT_ID,
    STUB_MISSING_DOCUMENT_ID,
)
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import ARCHIVE_IDEMPOTENCY
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.archive_document import archive_document
from palatium_ai.domain.mcp.external_schemas import EDMS_ARCHIVE_DOCUMENT_SCHEMA
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
)


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    ARCHIVE_IDEMPOTENCY.clear()


@pytest.mark.asyncio()
async def test_stub_archive_is_noop_not_fake_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await archive_document(document_id="stub-doc-1")
    assert result["status"] == "stub_noop"
    assert result["effect_applied"] is False
    assert result["stub"] is True


@pytest.mark.asyncio()
async def test_stub_archive_missing_and_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    missing = await archive_document(document_id=STUB_MISSING_DOCUMENT_ID)
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"

    forbidden = await archive_document(document_id=STUB_FORBIDDEN_DOCUMENT_ID)
    assert forbidden["code"] == "sed_forbidden"


@pytest.mark.asyncio()
async def test_live_archive_success_only_on_2xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    puts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal puts
        assert request.method == "PUT"
        puts += 1
        return httpx.Response(200, content=b"")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await archive_document(document_id="11111111-1111-1111-1111-111111111111")
    await client.aclose()
    assert result["status"] == "archived"
    assert result["effect_applied"] is True
    assert result["http_status"] == 200
    assert puts == 1


@pytest.mark.asyncio()
async def test_live_archive_forbidden_is_not_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await archive_document(document_id="11111111-1111-1111-1111-111111111111")
    await client.aclose()
    assert result.get("error") is True
    assert result["code"] == "sed_forbidden"
    assert result.get("effect_applied") is not True


@pytest.mark.asyncio()
async def test_archive_idempotent_replay_skips_second_put(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    puts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal puts
        puts += 1
        return httpx.Response(200, content=b"")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    doc = "22222222-2222-2222-2222-222222222222"
    with override_transport(transport):
        first = await archive_document(document_id=doc, idempotency_key="card-1")
        second = await archive_document(document_id=doc, idempotency_key="card-1")
    await client.aclose()
    assert first["effect_applied"] is True
    assert second["idempotent_replay"] is True
    assert second["effect_applied"] is True
    assert puts == 1


def test_host_pin_still_requires_hitl_for_archive() -> None:
    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="archive_document",
            description="Archive",
            inputSchema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
        ),
        server_name="edms",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.irreversible is True
    assert requires_interrupt_before_call(pin.side_effect, pin=pin) is True
    assert "idempotency_key" in EDMS_ARCHIVE_DOCUMENT_SCHEMA["properties"]
