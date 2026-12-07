"""Unit tests for EDMS directory registry + list/search tools."""

from __future__ import annotations

import json

from typing import Any

import httpx
import pytest

from mcp_servers.edms.edms_adapter.client.directories import (
    DirectoriesClient,
    child_path_for_parent,
    merge_directory_params,
)
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.directories.registry import ALL_DIRECTORIES, by_id, list_specs
from mcp_servers.edms.edms_adapter.directories.types import DirectoryCategory, DirectoryId
from mcp_servers.edms.edms_adapter.tools.directories.list_directories import list_directories
from mcp_servers.edms.edms_adapter.tools.directories.search_directory import (
    normalize_directory_hits,
    search_directory,
)


def test_registry_covers_every_directory_id() -> None:
    assert len(ALL_DIRECTORIES) == len(DirectoryId)
    for member in DirectoryId:
        spec = by_id(member)
        assert spec is not None
        assert spec.id is member
        assert spec.when_to_use.strip()
        assert spec.do_not_use_for.strip()
        assert spec.path.startswith("/api/")


def test_list_specs_category_filter() -> None:
    rows = list_specs(category="informational")
    assert rows
    assert all(spec.category is DirectoryCategory.INFORMATIONAL for spec in rows)
    assert list_specs(category="nope") == ()


@pytest.mark.asyncio()
async def test_list_directories_ok_and_unknown_category() -> None:
    ok = await list_directories()
    assert "error" not in ok
    assert ok["returned"] == len(DirectoryId)
    assert ok["next_steps"] == ["search_directory"]
    bad = await list_directories(category="nope")
    assert bad["error"] is True
    assert bad["code"] == "unknown_category"


@pytest.mark.asyncio()
async def test_search_directory_unknown_id() -> None:
    payload = await search_directory(directory_id="not_a_real_catalog")
    assert payload["error"] is True
    assert payload["code"] == "unknown_directory"
    assert "document_type" in payload["allowed"]


@pytest.mark.asyncio()
async def test_search_directory_stub_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    payload = await search_directory(directory_id="control_type", search="сроч")
    assert payload["stub"] is True
    assert payload["hits"]
    assert payload["hits"][0]["id"].startswith("stub-")
    assert "сроч" in payload["hits"][0]["name"] or "control_type" in payload["hits"][0]["name"]


def test_doc_profile_requires_category() -> None:
    spec = by_id(DirectoryId.DOC_PROFILE)
    assert spec is not None
    assert spec.requires_doc_category is True
    with pytest.raises(EdmsClientError) as exc:
        merge_directory_params(spec, search="", page=0, size=20, doc_category_const="")
    assert exc.value.code == "doc_category_required"
    params = merge_directory_params(spec, search="", page=0, size=20, doc_category_const="CONTRACT")
    assert params["docCategoryConst"] == "CONTRACT"
    assert params["listAttribute"] is False


def test_normalize_directory_hits_no_invented_ids() -> None:
    raw = {
        "content": [
            {"id": "11111111-1111-1111-1111-111111111111", "name": "Приказ"},
            {"name": "no-id-skipped"},
        ],
        "numberOfElements": 1,
    }
    hits = normalize_directory_hits(raw, limit=10, title_max_chars=80)
    assert len(hits) == 1
    assert hits[0]["id"] == "11111111-1111-1111-1111-111111111111"
    assert "secret" not in json.dumps(hits)


@pytest.mark.asyncio()
async def test_directories_client_live_mock() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url.path), dict(request.url.params)))
        return httpx.Response(
            200,
            json={
                "content": [{"id": "ct-1", "name": "Срочный"}],
                "number": 0,
                "size": 20,
                "numberOfElements": 1,
                "hasNext": False,
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    spec = by_id(DirectoryId.CONTROL_TYPE)
    assert spec is not None
    raw = await DirectoriesClient(edms).search(spec, bearer_token="tok", search="сроч", page=0, size=20)
    hits = normalize_directory_hits(raw, limit=20, title_max_chars=80)
    assert hits[0]["name"] == "Срочный"
    assert calls[0][0] == "/api/control-type"
    assert calls[0][1].get("search") == "сроч"
    await edms.aclose()


def test_region_and_oblast_share_one_catalog() -> None:
    """UI «области» map to the same api/region — one DirectoryId only."""
    assert by_id("region") is not None
    assert by_id("oblast") is None


def test_child_path_for_parent_subject_and_dept() -> None:
    subject = by_id(DirectoryId.SUBJECT_PARENTS)
    dept = by_id(DirectoryId.DEPARTMENTS_ROOTS)
    control = by_id(DirectoryId.CONTROL_TYPE)
    assert subject is not None
    assert dept is not None
    assert control is not None
    assert child_path_for_parent(subject, "parent-1") == "/api/subject/parent/parent-1"
    assert child_path_for_parent(dept, "dept-1") == "/api/department/child-departments/dept-1"
    with pytest.raises(EdmsClientError) as exc:
        child_path_for_parent(control, "x")
    assert exc.value.code == "parent_id_unsupported"


def test_supports_fts_name_flags_match_sot() -> None:
    fts_ids = {
        "correspondent",
        "delivery_method",
        "citizen_type",
        "region",
        "district",
        "city",
        "country",
        "departments_roots",
        "group",
    }
    for member in DirectoryId:
        spec = by_id(member)
        assert spec is not None
        assert spec.supports_fts_name is (member.value in fts_ids)


@pytest.mark.asyncio()
async def test_search_directory_fts_stub_and_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    ok = await search_directory(directory_id="correspondent", search="ООО Ромашка", match_mode="fts")
    assert ok["match_mode"] == "fts"
    assert ok["hits"]
    unsupported = await search_directory(directory_id="document_type", search="приказ", match_mode="fts")
    assert unsupported.get("error") is True
    assert unsupported.get("code") == "fts_unsupported"
    empty_q = await search_directory(directory_id="correspondent", search="", match_mode="fts")
    assert empty_q.get("code") == "fts_query_required"
    with_parent = await search_directory(directory_id="departments_roots", search="Отдел", match_mode="fts", parent_id="x")
    assert with_parent.get("code") == "fts_parent_unsupported"


@pytest.mark.asyncio()
async def test_search_directory_fts_404_soft_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_servers.edms.edms_adapter.tools._runtime import override_transport

    monkeypatch.setenv("EDMS_BASE_URL", "https://edms.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    with override_transport(edms):
        payload = await search_directory(directory_id="correspondent", search="НетТакогоООО", match_mode="fts")
    assert payload.get("error") is not True
    assert payload["hits"] == []
    assert payload["match_mode"] == "fts"
    assert "resolve_hint" in payload
    assert "invent" in payload["resolve_hint"].lower() or "HITL" in payload["resolve_hint"]
    await edms.aclose()


@pytest.mark.asyncio()
async def test_directories_client_fts_path_and_404() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url.path), dict(request.url.params)))
        if "missing" in str(request.url.params.get("fts", "")):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={"id": "corr-1", "name": "ООО Ромашка"})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    spec = by_id(DirectoryId.CORRESPONDENT)
    assert spec is not None
    raw = await DirectoriesClient(edms).search_fts_top_by_name(spec, bearer_token="tok", query="ООО Ромашка")
    assert raw["id"] == "corr-1"
    assert calls[0][0] == "/api/correspondent/fts-name"
    assert calls[0][1].get("fts") == "ООО Ромашка"
    with pytest.raises(EdmsClientError) as exc:
        await DirectoriesClient(edms).search_fts_top_by_name(spec, bearer_token="tok", query="missing-co")
    assert exc.value.code == "sed_not_found"
    dept = by_id(DirectoryId.DEPARTMENTS_ROOTS)
    assert dept is not None
    await DirectoriesClient(edms).search_fts_top_by_name(dept, bearer_token="tok", query="Отдел")
    assert any(path == "/api/department/fts-name" for path, _ in calls)
    await edms.aclose()


@pytest.mark.asyncio()
async def test_search_directory_parent_id_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EDMS_BASE_URL", raising=False)
    roots = await search_directory(directory_id="subject_parents")
    assert roots["stub"] is True
    assert "search_directory" in roots["next_steps"]
    assert "parent_id" in (roots.get("hydrate_hint") or "")
    child = await search_directory(directory_id="subject_parents", parent_id="subj-root-1")
    assert child["parent_id"] == "subj-root-1"
    assert child["hits"]

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url.path))
        return httpx.Response(
            200,
            json={"content": [{"id": "child-1", "name": "Child"}], "numberOfElements": 1},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    spec = by_id(DirectoryId.DEPARTMENTS_ROOTS)
    assert spec is not None
    await DirectoriesClient(edms).search(spec, bearer_token="tok", search="", page=0, size=20, parent_id="dept-root")
    assert calls == ["/api/department/child-departments/dept-root"]
    await edms.aclose()
