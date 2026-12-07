# mcp_servers/edms/edms_adapter/tools/get_employee.py

"""Tool: get_employee — card by id (+ optional roles/groups)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_optional_bool
from mcp_servers.edms.edms_adapter.client.normalize import summarize_employee_card, summarize_named_collection
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_FILTER_ID_MAX_CHARS


async def get_employee(
    employee_id: str,
    include_roles: str = "",
    include_groups: str = "",
) -> dict[str, Any]:
    """Fetch one SED employee card by exact id (nested post/department)."""
    cfg = config()
    emp_id = employee_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    want_roles = parse_optional_bool(include_roles, field_name="include_roles") is True
    want_groups = parse_optional_bool(include_groups, field_name="include_groups") is True
    params: dict[str, object] = {
        "employee_id": emp_id,
        "include_roles": include_roles,
        "include_groups": include_groups,
    }
    audit_tool_call(tool="get_employee", principal="mcp", params=params, outcome="start")
    if not emp_id:
        raise ValueError("employee_id is required")
    if "*" in emp_id or "?" in emp_id:
        raise ValueError("employee_id must be exact (no wildcards)")

    if not cfg.live:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "get_employee",
            "employee_id": emp_id,
            "employee": {
                "employee_id": emp_id,
                "display_name": f"Stub employee {emp_id}",
                "department": {"id": "stub-dept", "name": "Stub dept"},
                "post": {"id": "stub-post", "name": "Stub post"},
            },
            "next_steps": ["search_employees", "search_documents", "get_current_user"],
        }
        if want_roles:
            payload["roles"] = [{"id": "role-1", "name": "Stub role"}]
        if want_groups:
            payload["groups"] = [{"id": "group-1", "name": "Stub group"}]
        audit_tool_call(tool="get_employee", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        client = EmployeesClient(transport)
        raw = await client.get_by_id(bearer_token=token, employee_id=emp_id)
        payload = {
            "stub": False,
            "tool": "get_employee",
            "employee_id": emp_id,
            "employee": summarize_employee_card(raw, employee_id=emp_id, title_max_chars=cfg.title_max_chars),
            "next_steps": ["search_employees", "search_documents", "get_current_user"],
        }
        if want_roles:
            roles_raw = await client.list_roles(bearer_token=token, employee_id=emp_id)
            payload["roles"] = summarize_named_collection(roles_raw, title_max_chars=cfg.title_max_chars)
        if want_groups:
            groups_raw = await client.list_groups(bearer_token=token, employee_id=emp_id)
            payload["groups"] = summarize_named_collection(groups_raw, title_max_chars=cfg.title_max_chars)
        audit_tool_call(tool="get_employee", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_employee", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
