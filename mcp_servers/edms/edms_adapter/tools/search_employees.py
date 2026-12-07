# mcp_servers/edms/edms_adapter/tools/search_employees.py

"""Tool: search_employees — name fragment and/or EmployeeFilter fields."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_nonneg_int
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_EMPTY_QUERY,
    extract_total,
    normalize_employee_hits,
)
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_EMPLOYEE_QUERY_MAX_CHARS

_MAX = 10
_MATCH_LIST = frozenset({"", "list"})
_MATCH_FTS = frozenset({"fts"})


def _normalize_match_mode(raw: str) -> str:
    mode = raw.strip().lower()
    if mode in _MATCH_LIST:
        return "list"
    if mode in _MATCH_FTS:
        return "fts"
    raise EdmsClientError(
        code="invalid_match_mode",
        message="match_mode must be empty|list|fts",
        hint="fts = top-1 /fts-lastname; default list = POST /search",
        allowed=("list", "fts"),
    )


async def search_employees(
    query: str = "",
    first_name: str = "",
    last_name: str = "",
    middle_name: str = "",
    department_id: str = "",
    post_id: str = "",
    fired: str = "",
    active: str = "",
    page: str = "0",
    size: str = "",
    match_mode: str = "",
) -> dict[str, Any]:
    """Search employees by name fragment and optional EmployeeFilter fields."""
    cfg = config()
    q = query.strip()[:EDMS_EMPLOYEE_QUERY_MAX_CHARS]
    first = first_name.strip()
    last = last_name.strip()
    middle = middle_name.strip()
    dept = department_id.strip()
    post = post_id.strip()
    params: dict[str, object] = {
        "query": q,
        "first_name": first,
        "last_name": last,
        "middle_name": middle,
        "department_id": dept,
        "post_id": post,
        "fired": fired,
        "active": active,
        "page": page,
        "size": size,
        "match_mode": match_mode.strip(),
    }
    audit_tool_call(tool="search_employees", principal="mcp", params=params, outcome="start")

    if not any((q, first, last, middle, dept, post)):
        return as_tool_error(
            EdmsClientError(
                code="criterion_required",
                message="Provide query or name/department/post fields",
                hint="e.g. query=Иванов or last_name=Иванов&department_id=<uuid>",
            )
        )

    try:
        mode = _normalize_match_mode(match_mode)
        page_i = parse_nonneg_int(page, default=0, field_name="page")
        size_i = parse_nonneg_int(size, default=_MAX, field_name="size")
    except EdmsClientError as exc:
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    if size_i <= 0:
        size_i = _MAX

    if mode == "fts":
        return await _run_fts(
            q=q,
            last=last,
            first=first,
            middle=middle,
            dept=dept,
            post=post,
            params=params,
            live=cfg.live,
            title_max_chars=cfg.title_max_chars,
        )

    if not cfg.live:
        stub_q = q or last or first or "employee"
        return _stub_search(q=stub_q, params=params, match_mode="list")

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await EmployeesClient(transport).search(
            bearer_token=token,
            query=q,
            first_name=first,
            last_name=last,
            middle_name=middle,
            department_id=dept,
            post_id=post,
            fired=fired,
            active=active,
            page=page_i,
            size=size_i,
        )
        hits = normalize_employee_hits(
            raw,
            limit=size_i,
            title_max_chars=cfg.title_max_chars,
        )
        total = extract_total(raw, returned=len(hits))
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "search_employees",
            "match_mode": "list",
            "query": q,
            "hits": hits,
            "total": total,
            "returned": len(hits),
            "truncated": total > len(hits) or len(hits) >= size_i,
            "page": page_i,
            "next_steps": (["get_employee", "search_documents", "get_current_user"] if hits else ["search_employees"]),
        }
        if hits:
            payload["hydrate_hint"] = "For employee details call get_employee(employee_id) on each hit id."
        else:
            payload["resolve_hint"] = (
                "No employee hit — do not invent ids. Retry match_mode=list with clearer FIO, "
                "or ask the user (create employee is out of assistant scope / SED admin)."
            )
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


async def _run_fts(
    *,
    q: str,
    last: str,
    first: str,
    middle: str,
    dept: str,
    post: str,
    params: dict[str, object],
    live: bool,
    title_max_chars: int,
) -> dict[str, Any]:
    fts_q = last or q
    if not fts_q:
        err = EdmsClientError(
            code="fts_query_required",
            message="match_mode=fts requires query or last_name",
            hint="Pass the surname extracted from the document/email",
        )
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome=err.code)
        return as_tool_error(err)
    if any((first, middle, dept, post)):
        err = EdmsClientError(
            code="fts_filters_unsupported",
            message="match_mode=fts only accepts query/last_name (SED /fts-lastname)",
            hint="Drop first_name/middle_name/department_id/post_id or use match_mode=list",
        )
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome=err.code)
        return as_tool_error(err)

    if not live:
        return _stub_search(q=fts_q, params=params, match_mode="fts")

    cfg = config()
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        try:
            raw = await EmployeesClient(transport).search_fts_top_by_lastname(bearer_token=token, query=fts_q)
        except EdmsClientError as exc:
            if exc.code == "sed_not_found":
                payload = {
                    "stub": False,
                    "tool": "search_employees",
                    "match_mode": "fts",
                    "query": fts_q,
                    "hits": [],
                    "total": 0,
                    "returned": 0,
                    "truncated": False,
                    "next_steps": ["search_employees", "get_current_user"],
                    "resolve_hint": (
                        "No FTS last-name hit — do not invent employee_id. Retry match_mode=list for candidates, or ask the user."
                    ),
                }
                audit_tool_call(tool="search_employees", principal="user", params=params, outcome="fts_miss")
                return payload
            audit_tool_call(tool="search_employees", principal="user", params=params, outcome=exc.code)
            return as_tool_error(exc)
        wrapped = [raw] if isinstance(raw, dict) else raw
        hits = normalize_employee_hits(wrapped, limit=1, title_max_chars=title_max_chars)
        payload = {
            "stub": False,
            "tool": "search_employees",
            "match_mode": "fts",
            "query": fts_q,
            "hits": hits,
            "total": len(hits),
            "returned": len(hits),
            "truncated": False,
            "next_steps": ["get_employee", "search_documents", "get_current_user"],
            "hydrate_hint": "For employee details call get_employee(employee_id) on each hit id.",
        }
        audit_tool_call(tool="search_employees", principal="user", params=params, outcome="ok")
        return payload
    finally:
        if owns_transport():
            await transport.aclose()


def _stub_search(*, q: str, params: dict[str, object], match_mode: str = "list") -> dict[str, Any]:
    """Stub employee search with deterministic empty sentinel."""
    if q == STUB_EMPTY_QUERY:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "search_employees",
            "match_mode": match_mode,
            "query": q,
            "hits": [],
            "total": 0,
            "returned": 0,
            "truncated": False,
            "next_steps": ["search_employees"],
            "resolve_hint": ("No employee hit — do not invent ids. Ask user to pick (create employee ≠ assistant write)."),
        }
        audit_tool_call(tool="search_employees", principal="stub", params=params, outcome="empty")
        return payload
    hits = [
        {
            "employee_id": "stub-employee-1",
            "display_name": f"Stub match for {q[:60]}",
            "department": "stub-dept",
        },
    ]
    payload = {
        "stub": True,
        "tool": "search_employees",
        "match_mode": match_mode,
        "query": q,
        "hits": hits,
        "total": len(hits),
        "returned": len(hits),
        "truncated": False,
        "next_steps": ["get_employee", "get_current_user", "search_documents"],
        "hydrate_hint": "For employee details call get_employee(employee_id) on each hit id.",
    }
    audit_tool_call(tool="search_employees", principal="stub", params=params, outcome="ok")
    return payload
