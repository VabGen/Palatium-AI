# tests/unit/test_edms_adapter_w7_harden.py

"""W7: audit whitelist, card summarization, SED circuit, title caps."""

from __future__ import annotations

import json
import time

from pathlib import Path

import httpx
import pytest

from mcp_servers.edms.edms_adapter.audit import audit_safe_params
from mcp_servers.edms.edms_adapter.client.normalize import (
    merge_self_employee_profile,
    summarize_current_user,
    summarize_document_card,
    summarize_employee_card,
    truncate_text,
)
from mcp_servers.edms.edms_adapter.client.sed_circuit import SedUpstreamCircuit
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.current_user import get_current_user
from mcp_servers.edms.edms_adapter.tools.get_document import get_document
from palatium_ai.core.resilience.circuit import ConsecutiveFailureCircuit


def test_audit_whitelist_fingerprints_query_and_drops_secrets() -> None:
    safe = audit_safe_params(
        {
            "document_id": "d1",
            "query": "секретный договор Ромашка",
            "bearer": "eyJhbGciOiJIUzI1NiJ9.aaa.bbb",
            "token": "should-drop",
            "content": "full body",
            "actor_user_id": "alice",
        }
    )
    assert safe["document_id"] == "d1"
    assert safe["actor_user_id"] == "alice"
    assert safe["query_chars"] == len("секретный договор Ромашка")
    assert "query_sha16" in safe
    assert len(str(safe["query_sha16"])) == 16
    assert "query" not in safe
    assert "bearer" not in safe
    assert "token" not in safe
    assert "content" not in safe


def test_summarize_document_card_drops_summary_and_process() -> None:
    from mcp_servers.edms.edms_adapter.client.normalize import summarize_attachments_brief

    raw = {
        "id": "11111111-1111-1111-1111-111111111111",
        "shortSummary": "Договор поставки",
        "summary": "ОЧЕНЬ ДЛИННЫЙ ПОЛНЫЙ ТЕКСТ РЕЗЮМЕ " * 40,
        "status": {"status": "REGISTERED"},
        "docCategoryConstant": "CONTRACT",
        "regNumber": "12/34",
        "processHistory": [{"step": "sign"}],
        "attachments": [{"name": "scan.pdf"}],
        "documentType": {"id": 7, "name": "Договор"},
        "correspondent": {"id": "c1", "name": "ООО Ромашка"},
        "author": {"employeeId": "e1", "lastName": "Иванов", "firstName": "Иван"},
        "attachmentDocument": [{"id": "a1", "name": "scan.pdf"}],
        "process": {"id": "p1", "steps": [1, 2, 3]},
    }
    card = summarize_document_card(raw, document_id="x", title_max_chars=80)
    assert card["document_id"] == "11111111-1111-1111-1111-111111111111"
    assert card["title"] == "Договор поставки"
    assert card["status"] == "REGISTERED"
    assert card["category"] == "CONTRACT"
    assert card["reg_number"] == "12/34"
    assert card["document_type"] == {"id": "7", "name": "Договор"}
    assert card["correspondent"]["name"] == "ООО Ромашка"
    assert card["author"]["employee_id"] == "e1"
    assert "summary" not in card
    assert "processHistory" not in card
    assert "attachments" not in card
    assert "process" not in card
    brief = summarize_attachments_brief(raw)
    assert brief["count"] == 1
    assert brief["items"][0]["attachment_id"] == "a1"


def test_summarize_current_user_whitelist() -> None:
    raw = {
        "id": "e1",
        "lastName": "Иванов",
        "firstName": "Иван",
        "fullPostName": "Иванов Иван Иванович",
        "roles": [{"id": "r1", "name": "READER"}, "WRITER"],
        "authorities": [{"authority": "READ_EMPLOYEE"}, "UPDATE_DOCUMENT"],
        "departmentName": "Канцелярия",
        "passwordHash": "nope",
        "personalPhone": "+375...",
    }
    user = summarize_current_user(raw)
    assert user["employee_id"] == "e1"
    assert "Иванов" in user["display_name"]
    assert user["full_post_name"] == "Иванов Иван Иванович"
    assert "READER" in user["roles"]
    assert "r1" in user["role_ids"]
    assert "WRITER" in user["role_ids"]
    assert "READ_EMPLOYEE" in user["authorities"]
    assert "UPDATE_DOCUMENT" in user["authorities"]
    assert user["department"] == "Канцелярия"
    assert "passwordHash" not in user
    assert "personalPhone" not in user


def test_summarize_employee_card_drops_phone_email() -> None:
    card = summarize_employee_card(
        {
            "id": "e1",
            "lastName": "Иванов",
            "firstName": "Иван",
            "phone": "+375291112233",
            "email": "ivan@example.com",
            "mail": "ivan@example.com",
            "personalPhone": "+37544",
            "department": {"id": "d1", "name": "Канцелярия"},
            "post": {"id": "p1", "name": "Специалист"},
            "passwordHash": "secret",
        },
        employee_id="e1",
    )
    assert card["employee_id"] == "e1"
    assert "Иванов" in card["display_name"]
    assert card["department"]["name"] == "Канцелярия"
    assert card["post"]["name"] == "Специалист"
    for banned in ("phone", "email", "mail", "personalPhone", "passwordHash"):
        assert banned not in card


def test_summarize_current_user_fixture_me_fields() -> None:
    """Flat CurrentUser wire (departmentName / role UUIDs) — not nested department."""
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "edms" / "employee_me.json"
    raw = json.loads(fixture.read_text(encoding="utf-8"))
    user = summarize_current_user(raw)
    assert user["employee_id"] == "11111111-1111-1111-1111-111111111111"
    assert user["department"] == "Канцелярия"
    assert user["full_post_name"] == "Иванов Иван Иванович"
    assert user["role_ids"] == ["33333333-3333-3333-3333-333333333333"]
    assert "READ_EMPLOYEE" in user["authorities"]
    assert "extraIgnoredField" not in user


def test_merge_self_employee_profile_adds_contacts() -> None:
    base = {
        "employee_id": "e1",
        "display_name": "Иванов Иван",
        "department": "Канцелярия",
        "roles": [],
        "authorities": [],
    }
    merged = merge_self_employee_profile(
        base,
        {
            "phone": "+37529",
            "email": "a@b.by",
            "post": {"id": "p1", "name": "Специалист"},
            "department": {"id": "d1", "name": "Юротдел"},
        },
    )
    assert merged["phone"] == "+37529"
    assert merged["email"] == "a@b.by"
    assert merged["post"] == "Специалист"
    assert merged["department"] == "Юротдел"


@pytest.mark.asyncio()
async def test_live_get_current_user_resolves_role_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/me"):
            return httpx.Response(
                200,
                json={
                    "id": "e1",
                    "lastName": "Хомиченок",
                    "firstName": "Андрей",
                    "middleName": "Викторович",
                    "fullPostName": "Хомиченок Андрей Викторович",
                    "departmentName": "Канцелярия",
                    "roles": ["role-uuid-1"],
                    "authorities": [{"authority": "READ_EMPLOYEE"}],
                },
            )
        if request.url.path == "/api/employee/e1":
            return httpx.Response(
                200,
                json={
                    "id": "e1",
                    "phone": "+375291112233",
                    "email": "a.khomichenok@iba.by",
                    "department": {"id": "d1", "name": "Канцелярия"},
                    "post": {"id": "p1", "name": "Ведущий специалист"},
                },
            )
        if request.url.path.endswith("/role"):
            return httpx.Response(
                200,
                json=[{"id": "role-uuid-1", "name": "Делопроизводитель"}],
            )
        return httpx.Response(404, json={"error": "unexpected"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport):
        result = await get_current_user()
    await client.aclose()
    assert result.get("error") is not True
    assert result["display_name"].startswith("Хомиченок")
    assert result["department"] == "Канцелярия"
    assert result["post"] == "Ведущий специалист"
    assert result["phone"] == "+375291112233"
    assert result["email"] == "a.khomichenok@iba.by"
    assert result["full_post_name"].startswith("Хомиченок")
    assert result["role_ids"] == ["role-uuid-1"]
    assert result["roles"] == [{"id": "role-uuid-1", "name": "Делопроизводитель"}]
    assert "READ_EMPLOYEE" in result["authorities"]
    assert paths == [
        "GET /api/employee/me",
        "GET /api/employee/e1",
        "GET /api/employee/e1/role",
    ]


def test_truncate_text_progressive() -> None:
    assert truncate_text("abc", max_chars=10) == "abc"
    assert truncate_text("abcdefghij", max_chars=5).endswith("…")
    assert len(truncate_text("abcdefghij", max_chars=5)) == 5


def test_sed_circuit_matches_core_semantics() -> None:
    core = ConsecutiveFailureCircuit(failures_to_open=3, open_seconds=30.0)
    sed = SedUpstreamCircuit(failures_to_open=3, open_seconds=30.0)
    now = 1000.0
    for _ in range(3):
        assert core.allow_request(now) is True
        assert sed.allow_request(now) is True
        core.record_failure(now)
        sed.record_failure(now)
    assert core.allow_request(now) is False
    assert sed.allow_request(now) is False
    assert core.state == sed.state == "open"


@pytest.mark.asyncio()
async def test_transport_trips_circuit_on_repeated_5xx() -> None:
    circuit = SedUpstreamCircuit(failures_to_open=2, open_seconds=60.0)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": "down"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(
        base_url="http://sed.test",
        timeout_seconds=5.0,
        client=client,
        circuit=circuit,
    )
    from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError

    with pytest.raises(EdmsClientError) as first:
        await transport.request("GET", "/api/document/1", bearer_token="tok")
    assert first.value.code == "sed_http_error"
    with pytest.raises(EdmsClientError) as second:
        await transport.request("GET", "/api/document/1", bearer_token="tok")
    assert second.value.code == "sed_http_error"
    with pytest.raises(EdmsClientError) as third:
        await transport.request("GET", "/api/document/1", bearer_token="tok")
    assert third.value.code == "sed_circuit_open"
    assert calls == 2
    await client.aclose()


@pytest.mark.asyncio()
async def test_live_get_document_returns_summarized_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "tok")
    circuit = SedUpstreamCircuit(failures_to_open=99, open_seconds=1.0)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "11111111-1111-1111-1111-111111111111",
                "shortSummary": "Акт",
                "summary": "полный текст " * 100,
                "status": "NEW",
                "docCategoryConstant": "INTERN",
                "processHistory": [1, 2, 3],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(
        base_url="http://sed.test",
        timeout_seconds=5.0,
        client=client,
        circuit=circuit,
    )
    with override_transport(transport):
        result = await get_document(document_id="11111111-1111-1111-1111-111111111111")
    await client.aclose()
    assert result.get("error") is not True
    doc = result["document"]
    assert doc["title"] == "Акт"
    assert "summary" not in doc
    assert "processHistory" not in doc


def test_compose_wires_harden_env() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "EDMS_TITLE_MAX_CHARS" in text
    assert "EDMS_CIRCUIT_FAILURES" in text
    assert "EDMS_CIRCUIT_OPEN_SECONDS" in text
    assert "EDMS_TLS_VERIFY" in text


def test_circuit_half_open_probe_parity() -> None:
    # Align clocks: after open window, both allow exactly one probe.
    now = time.monotonic()
    core = ConsecutiveFailureCircuit(failures_to_open=1, open_seconds=0.01)
    sed = SedUpstreamCircuit(failures_to_open=1, open_seconds=0.01)
    assert core.allow_request(now)
    core.record_failure(now)
    assert sed.allow_request(now)
    sed.record_failure(now)
    later = now + 1.0
    assert core.allow_request(later) is True
    assert sed.allow_request(later) is True
    assert core.allow_request(later) is False
    assert sed.allow_request(later) is False
