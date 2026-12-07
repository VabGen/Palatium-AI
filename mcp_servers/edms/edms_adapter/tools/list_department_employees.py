# mcp_servers/edms/edms_adapter/tools/list_department_employees.py

"""Tool: list_department_employees — GET api/department/{id}/employees."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import normalize_employee_list_hits
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_FILTER_ID_MAX_CHARS

_MAX = 50


async def list_department_employees(department_id: str) -> dict[str, Any]:
    """List employees in one department; hydrate via get_employee."""
    cfg = config()
    dept_id = department_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    params: dict[str, object] = {"department_id": dept_id}
    audit_tool_call(tool="list_department_employees", principal="mcp", params=params, outcome="start")
    if not dept_id:
        raise ValueError("department_id is required")
    if "*" in dept_id or "?" in dept_id:
        raise ValueError("department_id must be exact (no wildcards)")

    if not cfg.live:
        hits = [
            {
                "employee_id": "stub-emp-1",
                "display_name": f"Stub employee in {dept_id}",
                "post": {"id": "post-1", "name": "Stub post"},
            }
        ]
        payload = {
            "stub": True,
            "tool": "list_department_employees",
            "department_id": dept_id,
            "hits": hits,
            "returned": 1,
            "truncated": False,
            "next_steps": ["get_employee", "search_employees"],
            "hydrate_hint": "Call get_employee(employee_id) for each hit.",
        }
        audit_tool_call(tool="list_department_employees", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await EmployeesClient(transport).list_department_employees(bearer_token=token, department_id=dept_id)
        hits = normalize_employee_list_hits(raw, limit=_MAX, title_max_chars=cfg.title_max_chars)
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "list_department_employees",
            "department_id": dept_id,
            "hits": hits,
            "returned": len(hits),
            "truncated": len(hits) >= _MAX,
            "next_steps": (["get_employee", "search_employees"] if hits else ["search_employees", "search_directory"]),
        }
        if hits:
            payload["hydrate_hint"] = "Call get_employee(employee_id) for each hit."
        audit_tool_call(tool="list_department_employees", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_department_employees", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
