# tests/unit/test_edms_adapter_w2_read_path.py

"""W2: empty / deny / auth-fail read-path drills for EDMS adapter."""

from __future__ import annotations

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.normalize import (
    EDMS_PAGE_SIZE_MAX,
    STUB_EMPTY_QUERY,
    STUB_FORBIDDEN_DOCUMENT_ID,
    STUB_MISSING_DOCUMENT_ID,
    clamp_page_size,
    normalize_document_hits,
)
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.get_document import get_document
from mcp_servers.edms.edms_adapter.tools.search_documents import search_documents
from mcp_servers.edms.edms_adapter.tools.search_employees import search_employees


def test_clamp_page_size_caps_and_defaults() -> None:
    assert clamp_page_size(0) == 5
    assert clamp_page_size(-3) == 5
    assert clamp_page_size(3) == 3
    assert clamp_page_size(10_000) == EDMS_PAGE_SIZE_MAX


def test_normalize_document_hits_skips_items_without_id() -> None:
    hits = normalize_document_hits(
        {
            "content": [
                {"shortSummary": "no id"},
                {"id": "ok-1", "shortSummary": "Keep"},
                "uuid-as-string",
            ],
            "totalElements": 99,
        },
        limit=10,
    )
    assert [h["document_id"] for h in hits] == ["ok-1", "uuid-as-string"]
    assert hits[0]["title"] == "Keep"


@pytest.mark.asyncio()
async def test_stub_search_empty_sentinel_does_not_invent_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await search_documents(query=STUB_EMPTY_QUERY)
    assert result["hits"] == []
    assert result["total"] == 0
    assert result["truncated"] is False
    assert "error" not in result


@pytest.mark.asyncio()
async def test_stub_get_document_missing_and_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    missing = await get_document(document_id=STUB_MISSING_DOCUMENT_ID)
    assert missing["error"] is True
    assert missing["code"] == "sed_not_found"
    assert "document" not in missing

    forbidden = await get_document(document_id=STUB_FORBIDDEN_DOCUMENT_ID)
    assert forbidden["code"] == "sed_forbidden"
    assert forbidden["status_code"] == 403


@pytest.mark.asyncio()
async def test_stub_employee_empty_sentinel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    result = await search_employees(query=STUB_EMPTY_QUERY)
    assert result["hits"] == []
    assert result["returned"] == 0


@pytest.mark.asyncio()
async def test_live_search_empty_content_no_invented_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "user-tok")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/full-search"
        return httpx.Response(200, json={"content": [], "totalElements": 0})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await search_documents(query="ничего нет")
    await client.aclose()
    assert result["stub"] is False
    assert result["hits"] == []
    assert result["total"] == 0
    assert result["truncated"] is False


@pytest.mark.asyncio()
async def test_live_search_forbidden_does_not_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "user-tok")
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(403, json={"message": "denied"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await search_documents(query="секрет")
    await client.aclose()
    assert paths == ["/api/full-search"]
    assert result["error"] is True
    assert result["code"] == "sed_forbidden"


@pytest.mark.asyncio()
async def test_live_get_document_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "bad-tok")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await get_document(document_id="11111111-1111-1111-1111-111111111111")
    await client.aclose()
    assert result["code"] == "sed_unauthorized"
    assert result["status_code"] == 401


@pytest.mark.asyncio()
async def test_live_search_falls_back_when_opensearch_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "user-tok")
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/api/full-search":
            return httpx.Response(404, json={})
        return httpx.Response(
            200,
            json={"content": [{"id": "d-fallback", "shortSummary": "from list"}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await search_documents(query="акт")
    await client.aclose()
    assert paths == ["/api/full-search", "/api/document"]
    assert result["source"] == "document-list-fallback"
    assert result["hits"][0]["document_id"] == "d-fallback"


@pytest.mark.asyncio()
async def test_live_token_missing_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.delenv("EDMS_USER_BEARER", raising=False)
    result = await search_documents(query="договор")
    assert result["error"] is True
    assert result["code"] == "sed_token_missing"
