# tests/unit/test_edms_advanced_search.py

"""Unit tests for structured document/employee search and attachment list."""

from __future__ import annotations

import json

import httpx
import pytest

from pydantic import ValidationError

from mcp_servers.edms.edms_adapter.client.attachment_text import extract_attachment_text
from mcp_servers.edms.edms_adapter.client.document_filter_json import parse_filter_json
from mcp_servers.edms.edms_adapter.client.documents import (
    document_filter_params,
    has_structured_document_filters,
)
from mcp_servers.edms.edms_adapter.client.employees import employee_search_body
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_document_includes
from mcp_servers.edms.edms_adapter.client.normalize import (
    normalize_attachment_hits,
    normalize_document_hits,
    normalize_task_hits,
    summarize_process_activity,
    summarize_queue_count,
)
from mcp_servers.edms.edms_adapter.client.tasks import task_filter_params
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.tools.download_document_attachment import (
    download_document_attachment,
)
from mcp_servers.edms.edms_adapter.tools.get_directory_item import get_directory_item
from mcp_servers.edms.edms_adapter.tools.get_document import get_document
from mcp_servers.edms.edms_adapter.tools.get_document_process_summary import (
    get_document_process_summary,
)
from mcp_servers.edms.edms_adapter.tools.get_employee import get_employee
from mcp_servers.edms.edms_adapter.tools.get_my_queue_counts import get_my_queue_counts
from mcp_servers.edms.edms_adapter.tools.get_my_work_stats import get_my_work_stats
from mcp_servers.edms.edms_adapter.tools.get_saved_search_filter import get_saved_search_filter
from mcp_servers.edms.edms_adapter.tools.get_task import get_task
from mcp_servers.edms.edms_adapter.tools.list_custom_views import list_custom_views
from mcp_servers.edms.edms_adapter.tools.list_department_employees import list_department_employees
from mcp_servers.edms.edms_adapter.tools.list_document_additional_documents import (
    list_document_additional_documents,
)
from mcp_servers.edms.edms_adapter.tools.list_document_attachments import list_document_attachments
from mcp_servers.edms.edms_adapter.tools.list_document_comments import list_document_comments
from mcp_servers.edms.edms_adapter.tools.list_document_facets import list_document_facets
from mcp_servers.edms.edms_adapter.tools.list_document_introductions import list_document_introductions
from mcp_servers.edms.edms_adapter.tools.list_document_recipients import list_document_recipients
from mcp_servers.edms.edms_adapter.tools.list_document_tasks import list_document_tasks
from mcp_servers.edms.edms_adapter.tools.list_recent_documents import list_recent_documents
from mcp_servers.edms.edms_adapter.tools.list_related_documents import list_related_documents
from mcp_servers.edms.edms_adapter.tools.list_saved_search_filters import list_saved_search_filters
from mcp_servers.edms.edms_adapter.tools.search_documents import search_documents
from mcp_servers.edms.edms_adapter.tools.search_employees import search_employees
from mcp_servers.edms.edms_adapter.tools.search_tasks import search_tasks
from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name
from palatium_ai.domain.mcp.external_schemas import (
    EdmsListDocumentAttachmentsInput,
    EdmsSearchDocumentsInput,
    EdmsSearchEmployeesInput,
    EdmsSearchTasksInput,
)


def test_search_documents_schema_query_or_structured() -> None:
    EdmsSearchDocumentsInput(query="акт")
    EdmsSearchDocumentsInput(reg_number="123")
    with pytest.raises(ValidationError):
        EdmsSearchDocumentsInput()


def test_search_employees_schema_requires_criterion() -> None:
    EdmsSearchEmployeesInput(query="Иванов")
    EdmsSearchEmployeesInput(department_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    with pytest.raises(ValidationError):
        EdmsSearchEmployeesInput()


def test_has_structured_document_filters() -> None:
    assert has_structured_document_filters(reg_number="1") is True
    assert has_structured_document_filters(query="x") is False
    assert has_structured_document_filters() is False


def test_document_filter_params_reg_and_category() -> None:
    params = document_filter_params(
        reg_number="123-ИСХ",
        category_constants="INCOMING,OUTGOING",
        doc_in_archive="BASE",
    )
    assert params["regNumber"] == "123-ИСХ"
    assert params["categoryConstants"] == ["INCOMING", "OUTGOING"]
    assert params["docInArchive"] == "BASE"
    assert "shortSummary" not in params


def test_document_filter_maps_query_to_short_summary() -> None:
    params = document_filter_params(query="поставка", author_last_name="Иванов")
    assert params["shortSummary"] == "поставка"
    assert params["authorLastName"] == "Иванов"


def test_employee_search_body_priority_and_defaults() -> None:
    body = employee_search_body(query="Петров", last_name="Сидоров", department_id="dept-1")
    assert body["lastName"] == "Сидоров"
    assert "fullPostName" not in body
    assert body["departmentId"] == ["dept-1"]
    assert body["active"] is True
    assert body["fired"] is False

    fired = employee_search_body(query="x", fired="true", active="false")
    assert fired["fired"] is True
    assert fired["active"] is False


def test_normalize_document_hits_enrichment() -> None:
    hits = normalize_document_hits(
        {
            "content": [
                {
                    "id": "doc-1",
                    "shortSummary": "Письмо",
                    "regNumber": "R-1",
                    "docCategoryConst": "INCOMING",
                    "status": "REGISTERED",
                    "score": 0.5,
                }
            ]
        },
        limit=5,
    )
    assert hits == [
        {
            "document_id": "doc-1",
            "title": "Письмо",
            "score": 0.5,
            "reg_number": "R-1",
            "category": "INCOMING",
            "status": "REGISTERED",
        }
    ]


def test_normalize_attachment_hits() -> None:
    hits = normalize_attachment_hits(
        [{"id": "a1", "name": "file.pdf", "size": 10, "type": "MAIN_ATTACHMENT"}],
        limit=5,
    )
    assert hits[0]["attachment_id"] == "a1"
    assert hits[0]["name"] == "file.pdf"


@pytest.mark.asyncio()
async def test_search_documents_structured_mock_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        return httpx.Response(
            200,
            json={"content": [{"id": "d1", "shortSummary": "hit", "regNumber": "N-1"}], "totalElements": 1},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)

    monkeypatch.setenv("EDMS_BASE_URL", "https://edms.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "token")
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.make_transport",
        lambda _cfg: edms,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.owns_transport",
        lambda: False,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.config",
        lambda: type(
            "C",
            (),
            {"live": True, "max_hits": 5, "title_max_chars": 160, "user_bearer": "token"},
        )(),
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.require_live_token",
        lambda _cfg: "token",
    )

    result = await search_documents(reg_number="N-1", category_constants="INCOMING")
    assert result.get("error") is not True
    assert result["source"] == "document-filter"
    assert seen["path"] == "/api/document"
    assert result["hits"][0]["document_id"] == "d1"
    await client.aclose()


@pytest.mark.asyncio()
async def test_search_employees_mock_body(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "id": "e1",
                        "lastName": "Иванов",
                        "firstName": "Иван",
                        "department": {"name": "Кадры"},
                    }
                ],
                "totalElements": 1,
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)

    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.make_transport",
        lambda _cfg: edms,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.owns_transport",
        lambda: False,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.config",
        lambda: type("C", (), {"live": True, "max_hits": 10, "title_max_chars": 160})(),
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.require_live_token",
        lambda _cfg: "token",
    )

    result = await search_employees(last_name="Иванов", department_id="dept-1", fired="false")
    assert seen["path"] == "/api/employee/search"
    assert seen["body"]["lastName"] == "Иванов"
    assert seen["body"]["departmentId"] == ["dept-1"]
    assert result["hits"][0]["employee_id"] == "e1"
    assert result["match_mode"] == "list"
    await client.aclose()


@pytest.mark.asyncio()
async def test_search_employees_fts_path_and_404(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url.path), dict(request.url.params)))
        fts = str(request.url.params.get("fts", ""))
        if fts.startswith("Нет"):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(
            200,
            json={"id": "e-fts", "lastName": "Петров", "firstName": "Пётр", "department": {"name": "ИТ"}},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.make_transport",
        lambda _cfg: edms,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.owns_transport",
        lambda: False,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.config",
        lambda: type("C", (), {"live": True, "max_hits": 10, "title_max_chars": 160})(),
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.require_live_token",
        lambda _cfg: "token",
    )

    hit = await search_employees(query="Петров", match_mode="fts")
    assert hit["match_mode"] == "fts"
    assert hit["hits"][0]["employee_id"] == "e-fts"
    assert calls[0][0] == "/api/employee/fts-lastname"
    assert calls[0][1].get("fts") == "Петров"

    miss = await search_employees(last_name="НетТакого", match_mode="fts")
    assert miss["hits"] == []
    assert "resolve_hint" in miss
    assert miss.get("error") is not True

    bad = await search_employees(query="Иванов", department_id="d1", match_mode="fts")
    assert bad.get("code") == "fts_filters_unsupported"

    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_employees.config",
        lambda: type("C", (), {"live": False, "max_hits": 10, "title_max_chars": 160})(),
    )
    stub = await search_employees(query="Сидоров", match_mode="fts")
    assert stub["stub"] is True
    assert stub["match_mode"] == "fts"
    await client.aclose()


@pytest.mark.asyncio()
async def test_list_document_attachments_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/attachment")
        return httpx.Response(200, json=[{"id": "att-1", "name": "a.pdf", "size": 9}])

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)

    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.list_document_attachments.make_transport",
        lambda _cfg: edms,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.list_document_attachments.owns_transport",
        lambda: False,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.list_document_attachments.config",
        lambda: type("C", (), {"live": True, "max_hits": 5, "title_max_chars": 160})(),
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.list_document_attachments.require_live_token",
        lambda _cfg: "token",
    )

    result = await list_document_attachments("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert result["attachments"][0]["attachment_id"] == "att-1"
    await client.aclose()


@pytest.mark.asyncio()
async def test_stub_search_documents_and_attachments() -> None:
    docs = await search_documents(query="договор")
    assert docs["stub"] is True
    assert docs["hits"]
    empty = await search_documents(query="__empty__")
    assert empty["hits"] == []

    atts = await list_document_attachments("stub-doc-1")
    assert atts["stub"] is True
    assert atts["attachments"]


def test_prefer_attachments_over_get_document() -> None:
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    tools = {"get_document", "list_document_attachments", "search_documents"}
    assert prefer_edms_tool_name(f"Покажи вложения документа {uuid}", tools) == "list_document_attachments"


def test_invalid_category_raises() -> None:
    with pytest.raises(EdmsClientError) as exc:
        document_filter_params(category_constants="NOPE", reg_number="1")
    assert exc.value.code == "invalid_category_constant"


def test_list_attachments_input_schema() -> None:
    EdmsListDocumentAttachmentsInput(document_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")


def test_filter_json_full_document_filter() -> None:
    params = parse_filter_json(
        json.dumps(
            {
                "regNumber": "99",
                "categoryConstants": ["CONTRACT"],
                "authorCurrentUser": True,
                "contractSumFrom": 10.5,
            }
        )
    )
    assert params["regNumber"] == "99"
    assert params["categoryConstants"] == ["CONTRACT"]
    assert params["authorCurrentUser"] is True
    assert params["contractSumFrom"] == 10.5
    with pytest.raises(EdmsClientError):
        parse_filter_json('{"notAField":1}')


def test_search_documents_schema_accepts_filter_json() -> None:
    EdmsSearchDocumentsInput(filter_json='{"regNumber":"1"}')


def test_task_filter_and_schema() -> None:
    EdmsSearchTasksInput(current_user_on_execution="true")
    params = task_filter_params(current_user_on_execution="true", task_status="ON_EXECUTION")
    assert params["currentUserOnExecution"] is True
    assert params["taskStatus"] == "ON_EXECUTION"
    hits = normalize_task_hits(
        {"content": [{"id": "t1", "taskText": "Сделай", "taskStatus": "ON_EXECUTION"}]},
        limit=5,
    )
    assert hits[0]["task_id"] == "t1"


def test_extract_text_plain() -> None:
    out = extract_attachment_text(b"hello", content_type="text/plain")
    assert out["text"] == "hello"
    assert out["extraction_source"] == "text_decode"


def _patch_live_search(monkeypatch: pytest.MonkeyPatch, edms: EdmsTransport) -> None:
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.make_transport",
        lambda _cfg: edms,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.owns_transport",
        lambda: False,
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.config",
        lambda: type("C", (), {"live": True, "max_hits": 5, "title_max_chars": 160})(),
    )
    monkeypatch.setattr(
        "mcp_servers.edms.edms_adapter.tools.search_documents.require_live_token",
        lambda _cfg: "token",
    )


@pytest.mark.asyncio()
async def test_search_documents_ext_path(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(
            200,
            json={"content": [{"id": "d-ext", "shortSummary": "ext"}], "totalElements": 1},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    _patch_live_search(monkeypatch, edms)
    result = await search_documents(query="акт", filter_json='{"categoryConstants":["INCOMING"]}')
    assert result["source"] == "full-search-ext"
    assert seen[0] == "/api/full-search/ext"
    await client.aclose()


@pytest.mark.asyncio()
async def test_free_text_plus_includes_uses_full_search_not_document_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alive: Канцлер FE uses /api/full-search; LLM includes must not divert to /api/document."""
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, str(request.url.query)))
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "id": "d-fts",
                        "shortSummary": "Об обеспечении права детей-инвалидов",
                    }
                ],
                "totalElements": 1,
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    _patch_live_search(monkeypatch, edms)
    result = await search_documents(
        query="Об обеспечении права детей-инвалидов",
        doc_in_archive="BASE",
        includes="DOCUMENT_TYPE,CORRESPONDENT",
        category_constants="INCOMING,OUTGOING",
    )
    assert result["source"] == "full-search-ext"
    assert seen[0][0] == "/api/full-search/ext"
    assert "/api/document" not in {path for path, _ in seen}
    await client.aclose()


@pytest.mark.asyncio()
async def test_plain_query_uses_full_search_like_kancler_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, str(request.url.query)))
        return httpx.Response(
            200,
            json={"content": [{"id": "d1", "shortSummary": "hit"}], "totalElements": 1},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    _patch_live_search(monkeypatch, edms)
    result = await search_documents(query="Общебелорусский день инвалидов", doc_in_archive="BASE")
    assert result["source"] == "full-search"
    assert seen[0][0] == "/api/full-search"
    assert "sort=createDate%2CDESC" in seen[0][1] or "sort=createDate,DESC" in seen[0][1]
    await client.aclose()


@pytest.mark.asyncio()
async def test_search_tasks_and_download_stub() -> None:
    tasks = await search_tasks(current_user_on_execution="true")
    assert tasks["stub"] is True
    assert tasks["hits"]
    dl = await download_document_attachment("stub-doc-1", "stub-att-1")
    assert dl["stub"] is True
    assert dl["text"] == "stub attachment"


def test_prefer_tasks_and_download() -> None:
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    tools = {"search_tasks", "search_documents", "get_document"}
    assert prefer_edms_tool_name("Мои поручения на исполнении", tools) == "search_tasks"
    tools2 = {"download_document_attachment", "list_document_attachments", "get_document"}
    assert prefer_edms_tool_name(f"Скачай содержимое вложения документа {uuid}", tools2) == "download_document_attachment"


def test_prefer_analytics_tools() -> None:
    tools = {
        "get_my_work_stats",
        "list_recent_documents",
        "list_saved_search_filters",
        "search_documents",
    }
    assert prefer_edms_tool_name("Дай статистику по работе на контроле", tools) == "get_my_work_stats"
    assert prefer_edms_tool_name("Покажи недавние документы", tools) == "list_recent_documents"
    assert prefer_edms_tool_name("Список сохранённых фильтров поиска", tools) == "list_saved_search_filters"


@pytest.mark.asyncio()
async def test_analytics_stubs() -> None:
    assert (await get_my_work_stats()).get("stats", {}).get("work") == 2
    assert (await list_recent_documents())["hits"]
    assert (await list_saved_search_filters())["filters"]
    facets = await list_document_facets(facet="status_group")
    assert facets["values"]
    card = await get_document("stub-doc-1", include_dates="true", include_permissions="true")
    assert card["document"].get("create_date")
    assert card["document"].get("correspondent")
    assert card["attachments_summary"]["items"]
    assert "DOCUMENT_READ" in card["allowed_operations"]


def test_document_includes_http_sot_only() -> None:
    assert parse_document_includes("CORRESPONDENT,DOCUMENT_TYPE") == [
        "CORRESPONDENT",
        "DOCUMENT_TYPE",
    ]
    with pytest.raises(EdmsClientError) as exc:
        parse_document_includes("ATTACHMENT")
    assert exc.value.code == "invalid_document_includes"
    params = document_filter_params(query="акт", includes="CORRESPONDENT")
    assert params["includes"] == ["CORRESPONDENT"]
    assert params["shortSummary"] == "акт"


@pytest.mark.asyncio()
async def test_search_hydrate_hint_and_includes_reject() -> None:
    found = await search_documents(query="договор")
    assert found["hits"]
    assert found["hydrate_hint"]
    assert "get_document" in found["next_steps"]
    bad = await search_documents(query="x", includes="PROCESS")
    assert bad.get("error") is True
    assert bad.get("code") == "invalid_document_includes"


@pytest.mark.asyncio()
async def test_entity_hydrate_stubs() -> None:
    emp = await get_employee("stub-employee-1")
    assert emp["employee"]["employee_id"] == "stub-employee-1"
    assert emp["employee"].get("department")
    task = await get_task("stub-doc-1", "stub-task-1", include_permissions="true")
    assert task["task"]["task_id"] == "stub-task-1"
    assert "TASK_READ" in task["allowed_operations"]
    item = await get_directory_item("document_type", "stub-1")
    assert item["item"]["id"] == "stub-1"
    redirected = await get_directory_item("employees", "stub-1")
    assert redirected.get("code") == "use_get_employee"
    people = await search_employees(query="Иванов")
    assert "get_employee" in people["next_steps"]
    assert people.get("hydrate_hint")
    tasks = await search_tasks(current_user_on_execution="true")
    assert "get_task" in tasks["next_steps"]


@pytest.mark.asyncio()
async def test_read_gap_slice_stubs() -> None:
    doc_id = "stub-doc-1"
    listed = await list_document_tasks(doc_id)
    assert listed["hits"][0]["document_id"] == doc_id
    assert "get_task" in listed["next_steps"]
    related = await list_related_documents(doc_id)
    assert related["hits"][0]["document_id"]
    assert "get_document" in related["next_steps"]
    process = await get_document_process_summary(doc_id)
    assert process["process"]["activities"]
    assert "conditionCatalog" not in process["process"]
    assert "xml" not in process["process"]
    saved = await get_saved_search_filter("stub-filter-1")
    assert saved["filter"]["filter_id"] == "stub-filter-1"
    queue = await get_my_queue_counts(metric="task_overdue")
    assert queue["counts"]["count"] == 3
    task_stats = await get_my_work_stats(scope="executor", entity="task")
    assert task_stats["entity"] == "task"
    assert task_stats["stats"]["work"] == 2
    bad_smdo = await get_my_work_stats(scope="smdo", entity="task")
    assert bad_smdo.get("error") is True
    emp = await get_employee("stub-employee-1", include_roles="true", include_groups="true")
    assert emp["roles"][0]["name"]
    assert emp["groups"][0]["name"]
    card = await get_document(doc_id)
    assert "list_document_tasks" in card["next_steps"]
    assert "list_related_documents" in card["next_steps"]
    assert "get_document_process_summary" in card["next_steps"]


def test_prefer_document_read_extensions() -> None:
    uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    tools = {
        "list_document_tasks",
        "list_related_documents",
        "get_document_process_summary",
        "get_document",
        "search_tasks",
        "get_my_work_stats",
        "get_my_queue_counts",
        "list_saved_search_filters",
        "list_custom_views",
        "list_document_recipients",
        "list_document_introductions",
        "list_document_additional_documents",
        "list_document_comments",
        "list_department_employees",
        "search_employees",
    }
    assert prefer_edms_tool_name(f"Покажи поручения документа {uuid}", tools) == "list_document_tasks"
    assert prefer_edms_tool_name(f"Какие связанные документы у {uuid}", tools) == "list_related_documents"
    assert prefer_edms_tool_name(f"Покажи процесс/маршрут документа {uuid}", tools) == "get_document_process_summary"
    assert prefer_edms_tool_name("Сколько у меня в очереди на ознакомление", tools) == "get_my_queue_counts"
    assert prefer_edms_tool_name("Статистика по поручениям на исполнении", tools) == "get_my_work_stats"
    assert prefer_edms_tool_name("Какие у меня пользовательские представления", tools) == "list_custom_views"
    assert prefer_edms_tool_name(f"Покажи получателей документа {uuid}", tools) == "list_document_recipients"
    assert prefer_edms_tool_name(f"Кто на ознакомлении по документу {uuid}", tools) == "list_document_introductions"
    assert prefer_edms_tool_name(f"Дополнительные документы к {uuid}", tools) == "list_document_additional_documents"
    assert prefer_edms_tool_name(f"Комментарии к документу {uuid}", tools) == "list_document_comments"
    assert prefer_edms_tool_name("Сотрудники подразделения", tools) == "list_department_employees"
    tools_resolve = {
        "search_directory",
        "search_employees",
        "search_documents",
        "list_directories",
        "get_directory_item",
        "get_employee",
    }
    assert prefer_edms_tool_name("Найди контрагента ООО Ромашка в справочнике", tools_resolve) == "search_directory"
    assert prefer_edms_tool_name("Точная фамилия сотрудника Сидоров", tools_resolve) == "search_employees"
    assert prefer_edms_tool_name("Корреспондента из письма нет в справочнике", tools_resolve) == "search_directory"


@pytest.mark.asyncio()
async def test_prior_wave_gap_stubs() -> None:
    views = await list_custom_views()
    assert views["views"][0]["id"]
    assert "search_documents" in views["next_steps"]
    doc_id = "stub-doc-1"
    assert (await list_document_recipients(doc_id))["hits"]
    assert (await list_document_introductions(doc_id))["hits"]
    assert (await list_document_additional_documents(doc_id))["hits"]
    assert (await list_document_comments(doc_id))["hits"]
    dept = await list_department_employees("stub-dept-1")
    assert dept["hits"][0]["employee_id"]
    assert "get_employee" in dept["next_steps"]
    card = await get_document(doc_id)
    assert "list_document_recipients" in card["next_steps"]
    assert "list_document_comments" in card["next_steps"]


@pytest.mark.asyncio()
async def test_custom_views_and_card_satellite_paths() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url.path))
        path = str(request.url.path)
        if path == "/api/custom-view":
            return httpx.Response(200, json=[{"id": "cv-1", "name": "My view", "filter": {"x": 1}}])
        if path.endswith("/recipient"):
            return httpx.Response(200, json=[{"id": "r1", "name": "R"}])
        if path.endswith("/introduction"):
            return httpx.Response(200, json=[{"id": "i1", "name": "I"}])
        if path.endswith("/additional-document"):
            return httpx.Response(200, json=[{"id": "a1", "name": "A"}])
        if path.startswith("/api/document-comment/"):
            return httpx.Response(200, json=[{"id": "c1", "text": "note"}])
        if path.endswith("/employees"):
            return httpx.Response(
                200,
                json=[{"id": "e1", "displayName": "Emp", "post": {"id": "p1", "name": "Post"}}],
            )
        return httpx.Response(404, json={"error": "unexpected"})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://edms.test")
    edms = EdmsTransport(base_url="https://edms.test", timeout_seconds=5.0, client=client)
    from mcp_servers.edms.edms_adapter.client.custom_views import CustomViewsClient
    from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
    from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
    from mcp_servers.edms.edms_adapter.client.normalize import (
        normalize_additional_document_hits,
        normalize_comment_hits,
        normalize_employee_list_hits,
        normalize_introduction_hits,
        normalize_recipient_hits,
    )

    views = await CustomViewsClient(edms).list_mine(bearer_token="tok")
    assert views[0]["id"] == "cv-1"
    docs = DocumentsClient(edms)
    recip = normalize_recipient_hits(
        await docs.list_recipients(bearer_token="tok", document_id="d1"),
        limit=10,
        title_max_chars=80,
    )
    assert recip
    intros = normalize_introduction_hits(
        await docs.list_introductions(bearer_token="tok", document_id="d1"),
        limit=10,
        title_max_chars=80,
    )
    assert intros
    adds = normalize_additional_document_hits(
        await docs.list_additional_documents(bearer_token="tok", document_id="d1"),
        limit=10,
        title_max_chars=80,
    )
    assert adds
    comments = normalize_comment_hits(
        await docs.list_comments(bearer_token="tok", document_id="d1"),
        limit=10,
        title_max_chars=80,
    )
    assert comments
    emps = normalize_employee_list_hits(
        await EmployeesClient(edms).list_department_employees(bearer_token="tok", department_id="dept-1"),
        limit=10,
        title_max_chars=80,
    )
    assert emps[0]["employee_id"] == "e1"
    assert "/api/custom-view" in calls
    assert "/api/document/d1/recipient" in calls
    assert "/api/document/d1/introduction" in calls
    assert "/api/document/d1/additional-document" in calls
    assert "/api/document-comment/d1" in calls
    assert "/api/department/dept-1/employees" in calls
    await edms.aclose()


def test_process_and_queue_normalize_whitelist() -> None:
    process = summarize_process_activity(
        {
            "xml": "<bpmn/>",
            "conditionCatalog": {"secret": True},
            "activities": [{"activityId": "A1", "activityType": "userTask"}],
            "incidents": [{"id": "i1", "message": "fail"}],
            "history": ["A1"],
        }
    )
    assert process["activities"][0]["activity_id"] == "A1"
    assert process["has_xml"] is True
    assert "conditionCatalog" not in process
    assert "xml" not in process
    assert summarize_queue_count({"count": 7}) == {"count": 7}
