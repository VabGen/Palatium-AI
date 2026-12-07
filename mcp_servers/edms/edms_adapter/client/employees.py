# mcp_servers/edms/edms_adapter/client/employees.py

"""Employee me / search against JavaEdms EmployeeController."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_optional_bool
from mcp_servers.edms.edms_adapter.client.normalize import clamp_page_size
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport


def employee_search_body(
    *,
    query: str = "",
    first_name: str = "",
    last_name: str = "",
    middle_name: str = "",
    department_id: str = "",
    post_id: str = "",
    fired: str = "",
    active: str = "",
) -> dict[str, Any]:
    """Body for ``POST api/employee/search`` (EmployeeFilter subset)."""
    q = query.strip()
    first = first_name.strip()
    last = last_name.strip()
    middle = middle_name.strip()
    dept = department_id.strip()
    post = post_id.strip()

    if not any((q, first, last, middle, dept, post)):
        raise EdmsClientError(
            code="query_required",
            message="employee search requires query or name/department/post fields",
            hint="Provide query or last_name / department_id / …",
        )

    body: dict[str, Any] = {}
    # Explicit FIO fields win over query shorthand for the same keys.
    if last:
        body["lastName"] = last
    elif q:
        body["lastName"] = q
        body["fullPostName"] = q
    if first:
        body["firstName"] = first
    if middle:
        body["middleName"] = middle
    if dept:
        body["departmentId"] = [dept]
    if post:
        body["postId"] = post

    fired_flag = parse_optional_bool(fired, field_name="fired")
    active_flag = parse_optional_bool(active, field_name="active")
    body["fired"] = False if fired_flag is None else fired_flag
    body["active"] = True if active_flag is None else active_flag
    return body


class EmployeesClient:
    """Thin employee API surface."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def get_me(self, *, bearer_token: str) -> Any:
        """``GET api/employee/me``."""
        response = await self._transport.request(
            "GET",
            "/api/employee/me",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_by_id(self, *, bearer_token: str, employee_id: str) -> Any:
        """``GET api/employee/{id}`` — SED hard-expands post + department."""
        eid = employee_id.strip()
        if not eid:
            raise EdmsClientError(
                code="employee_id_required",
                message="employee_id is required",
                hint="Take employee_id from search_employees hits",
            )
        response = await self._transport.request(
            "GET",
            f"/api/employee/{eid}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_roles(self, *, bearer_token: str, employee_id: str) -> Any:
        """``GET api/employee/{id}/role``."""
        eid = employee_id.strip()
        if not eid:
            raise EdmsClientError(
                code="employee_id_required",
                message="employee_id is required",
                hint="Take employee_id from search_employees / get_employee",
            )
        response = await self._transport.request(
            "GET",
            f"/api/employee/{eid}/role",
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_groups(self, *, bearer_token: str, employee_id: str) -> Any:
        """``GET api/employee/{id}/group``."""
        eid = employee_id.strip()
        if not eid:
            raise EdmsClientError(
                code="employee_id_required",
                message="employee_id is required",
                hint="Take employee_id from search_employees / get_employee",
            )
        response = await self._transport.request(
            "GET",
            f"/api/employee/{eid}/group",
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_department_employees(self, *, bearer_token: str, department_id: str) -> Any:
        """``GET api/department/{id}/employees``."""
        dept = department_id.strip()
        if not dept or "*" in dept or "?" in dept:
            raise EdmsClientError(
                code="invalid_department_id",
                message="department_id must be an exact id",
                hint="Take department_id from search_directory(departments_roots) / get_directory_item",
            )
        response = await self._transport.request(
            "GET",
            f"/api/department/{dept}/employees",
            bearer_token=bearer_token,
        )
        return response.json()

    async def search(
        self,
        *,
        bearer_token: str,
        query: str = "",
        first_name: str = "",
        last_name: str = "",
        middle_name: str = "",
        department_id: str = "",
        post_id: str = "",
        fired: str = "",
        active: str = "",
        page: int = 0,
        size: int = 10,
    ) -> Any:
        """``POST api/employee/search``."""
        if page < 0:
            raise EdmsClientError(
                code="invalid_page",
                message="page must be >= 0",
                hint="Use page=0 for the first page",
            )
        body = employee_search_body(
            query=query,
            first_name=first_name,
            last_name=last_name,
            middle_name=middle_name,
            department_id=department_id,
            post_id=post_id,
            fired=fired,
            active=active,
        )
        response = await self._transport.request(
            "POST",
            "/api/employee/search",
            bearer_token=bearer_token,
            params={"page": page, "size": clamp_page_size(size, default=10)},
            json_body=body,
        )
        return response.json()

    async def search_fts_top_by_lastname(self, *, bearer_token: str, query: str) -> Any:
        """``GET api/employee/fts-lastname?fts=`` — single top hit or raise ``sed_not_found``."""
        q = query.strip()
        if not q:
            raise EdmsClientError(
                code="fts_query_required",
                message="match_mode=fts requires a non-empty last-name query",
                hint="Pass query or last_name with the surname from the document/email",
            )
        response = await self._transport.request(
            "GET",
            "/api/employee/fts-lastname",
            bearer_token=bearer_token,
            params={"fts": q},
        )
        return response.json()
