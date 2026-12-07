# mcp_servers/edms/edms_adapter/tools/current_user.py

"""Tool: get_current_user."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import (
    merge_self_employee_profile,
    summarize_current_user,
    summarize_named_collection,
)
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport


async def get_current_user() -> dict[str, Any]:
    """Return the authenticated SED employee profile.

    Chain: ``GET api/employee/me`` → optional ``GET api/employee/{id}`` (contacts /
    post) → ``GET api/employee/{id}/role`` (role names). Role/employee lookups are
    best-effort: ``/me`` success still returns the card.
    """
    cfg = config()
    audit_tool_call(tool="get_current_user", principal="mcp", params={}, outcome="start")
    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_current_user",
            "employee_id": "stub-employee-1",
            "display_name": "Stub User",
            "full_post_name": "Stub Post",
            "department": "stub-dept",
            "post": "Stub post",
            "phone": "+375290000000",
            "email": "stub@example.com",
            "role_ids": ["stub-role-1"],
            "roles": [{"id": "stub-role-1", "name": "READER"}],
            "authorities": ["READ_EMPLOYEE"],
            "next_steps": [
                "search_documents",
                "search_employees",
                "get_document",
            ],
        }
        audit_tool_call(tool="get_current_user", principal="stub", params={}, outcome="ok")
        return payload
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        client = EmployeesClient(transport)
        data = await client.get_me(bearer_token=token)
        user = summarize_current_user(data, title_max_chars=cfg.title_max_chars)
        emp_id = user.get("employee_id")
        if isinstance(emp_id, str) and emp_id.strip():
            try:
                card_raw = await client.get_by_id(bearer_token=token, employee_id=emp_id)
                user = merge_self_employee_profile(user, card_raw, title_max_chars=cfg.title_max_chars)
            except EdmsClientError:
                pass
            try:
                roles_raw = await client.list_roles(bearer_token=token, employee_id=emp_id)
                named = summarize_named_collection(roles_raw, title_max_chars=cfg.title_max_chars)
                if named:
                    user["roles"] = named
            except EdmsClientError:
                # Keep role_ids / me authorities; names are additive.
                pass
        audit_tool_call(tool="get_current_user", principal="user", params={}, outcome="ok")
        return {
            "stub": False,
            "tool": "get_current_user",
            **user,
            "next_steps": ["search_documents", "search_employees", "get_document"],
        }
    except EdmsClientError as exc:
        audit_tool_call(tool="get_current_user", principal="user", params={}, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
