# tests/unit/test_edms_adapter_client.py

"""Contract tests for EDMS adapter SED client (MockTransport, JavaEdms URL/params)."""

from __future__ import annotations

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.documents import (
    DocumentsClient,
    document_list_fallback_params,
    full_search_params,
)
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient, employee_search_body
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.resources.playbook import PLAYBOOK_TEXT, PLAYBOOK_URI
from mcp_servers.edms.edms_adapter.tools.archive_document import archive_document
from mcp_servers.edms.edms_adapter.tools.current_user import get_current_user
from mcp_servers.edms.edms_adapter.tools.get_document import get_document
from mcp_servers.edms.edms_adapter.tools.search_documents import search_documents
from mcp_servers.edms.edms_adapter.tools.search_employees import search_employees


def test_full_search_params_use_doc_in_archive_not_boolean() -> None:
    params = full_search_params(search="договор", doc_in_archive="BASE", page=0, size=5)
    assert params == {
        "search": "договор",
        "docInArchive": "BASE",
        "page": 0,
        "size": 5,
        "sort": "createDate,DESC",
    }
    assert "inArchive" not in params


def test_full_search_params_reject_invalid_archive_slice() -> None:
    with pytest.raises(EdmsClientError) as exc:
        full_search_params(search="x", doc_in_archive="YES")  # type: ignore[arg-type]
    assert exc.value.code == "invalid_doc_in_archive"
    assert "BASE" in exc.value.allowed


def test_employee_search_body_maps_query() -> None:
    body = employee_search_body(query="Иванов")
    assert body["lastName"] == "Иванов"
    assert body["fullPostName"] == "Иванов"
    assert body["active"] is True


def test_document_list_fallback_params() -> None:
    params = document_list_fallback_params(search="акт")
    assert params["shortSummary"] == "акт"
    assert params["full"] == "false"


@pytest.mark.asyncio()
async def test_documents_client_full_search_path() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        assert request.url.path == "/api/full-search"
        assert request.url.params["docInArchive"] == "BASE"
        assert request.url.params["search"] == "supply"
        return httpx.Response(200, json={"content": [{"id": "d1", "shortSummary": "Supply"}]})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://sed.test")
    docs = DocumentsClient(EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client))
    raw = await docs.full_search(bearer_token="user-jwt", search="supply", doc_in_archive="BASE")
    assert raw["content"][0]["id"] == "d1"
    assert seen["authorization"] == "Bearer user-jwt"
    await client.aclose()


@pytest.mark.asyncio()
async def test_documents_client_archive_put_body() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://sed.test")
    docs = DocumentsClient(EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client))
    await docs.archive_document(bearer_token="tok", document_id="11111111-1111-1111-1111-111111111111")
    assert seen["method"] == "PUT"
    assert seen["path"] == "/api/document/11111111-1111-1111-1111-111111111111/archive"
    assert b'"inArchive": true' in seen["body"] or b'"inArchive":true' in seen["body"]
    await client.aclose()


@pytest.mark.asyncio()
async def test_employees_client_me_and_search_paths() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/me"):
            return httpx.Response(200, json={"id": "e1", "lastName": "Stub"})
        return httpx.Response(200, json={"content": [{"id": "e2", "lastName": "Ivanov", "firstName": "Ivan"}]})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://sed.test")
    emp = EmployeesClient(EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client))
    me = await emp.get_me(bearer_token="tok")
    search = await emp.search(bearer_token="tok", query="Ivanov")
    assert me["id"] == "e1"
    assert search["content"][0]["id"] == "e2"
    assert paths == ["GET /api/employee/me", "POST /api/employee/search"]
    await client.aclose()


@pytest.mark.asyncio()
async def test_stub_tools_have_next_steps_and_no_invented_empty_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    me = await get_current_user()
    assert me["next_steps"]
    assert "employee_id" in me

    docs = await search_documents(query="договор", doc_in_archive="BASE")
    assert docs["hits"]
    assert docs["truncated"] is True
    assert "get_document" in docs["next_steps"]

    card = await get_document(document_id="stub-doc-1")
    assert card["document_id"] == "stub-doc-1"
    assert "archive_document" in card["next_steps"]

    people = await search_employees(query="Иванов")
    assert people["hits"][0]["employee_id"]
    assert people["truncated"] is False

    archived = await archive_document(document_id="stub-doc-1")
    assert archived["status"] == "stub_noop"
    assert archived["effect_applied"] is False


@pytest.mark.asyncio()
async def test_archive_rejects_wildcards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="wildcards"):
        await archive_document(document_id="doc-*")


def test_playbook_covers_w1_chains() -> None:
    assert PLAYBOOK_URI == "edms://playbook"
    for name in (
        "get_current_user",
        "search_documents",
        "get_document",
        "search_employees",
        "archive_document",
    ):
        assert name in PLAYBOOK_TEXT
