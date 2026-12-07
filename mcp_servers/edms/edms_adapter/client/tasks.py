# mcp_servers/edms/edms_adapter/client/tasks.py

"""Task list against JavaEdms TaskController (HTTP TaskFilter)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import (
    append_query_value,
    parse_optional_bool,
    split_csv,
)
from mcp_servers.edms.edms_adapter.client.normalize import clamp_page_size
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport

_TASK_STATUSES = frozenset({"ON_EXECUTION", "EXECUTED"})
_TASK_INCLUDES = frozenset({"DOCUMENT", "DOCUMENT_CORRESPONDENT"})


def task_filter_params(
    *,
    task_text: str = "",
    document_reg_num: str = "",
    task_status: str = "",
    executor_first_name: str = "",
    executor_last_name: str = "",
    executor_middle_name: str = "",
    current_user_author: str = "",
    current_user_on_control: str = "",
    current_user_on_execution: str = "",
    current_user_expires_task: str = "",
    current_user_overdue: str = "",
    current_user_endless: str = "",
    fetch_executors: str = "",
    includes: str = "",
    page: int = 0,
    size: int = 10,
) -> dict[str, Any]:
    """Build ``GET api/task`` query from HTTP TaskFilter fields."""
    if page < 0:
        raise EdmsClientError(
            code="invalid_page",
            message="page must be >= 0",
            hint="Use page=0 for the first page",
        )
    params: dict[str, Any] = {
        "page": page,
        "size": clamp_page_size(size, default=10),
    }
    append_query_value(params, "taskText", task_text.strip())
    append_query_value(params, "documentRegNum", document_reg_num.strip())
    status = task_status.strip().upper()
    if status:
        if status not in _TASK_STATUSES:
            raise EdmsClientError(
                code="invalid_task_status",
                message=f"Unknown task_status: {task_status!r}",
                hint="Use ON_EXECUTION or EXECUTED",
            )
        params["taskStatus"] = status
    append_query_value(params, "executorFirstName", executor_first_name.strip())
    append_query_value(params, "executorLastName", executor_last_name.strip())
    append_query_value(params, "executorMiddleName", executor_middle_name.strip())

    for key, raw in (
        ("currentUserAuthor", current_user_author),
        ("currentUserOnControl", current_user_on_control),
        ("currentUserOnExecution", current_user_on_execution),
        ("currentUserExpiresTask", current_user_expires_task),
        ("currentUserOverdue", current_user_overdue),
        ("currentUserEndless", current_user_endless),
        ("fetchExecutors", fetch_executors),
    ):
        flag = parse_optional_bool(raw, field_name=key)
        if flag is not None:
            params[key] = flag

    include_vals = [item.upper() for item in split_csv(includes)]
    for item in include_vals:
        if item not in _TASK_INCLUDES:
            raise EdmsClientError(
                code="invalid_task_includes",
                message=f"Unknown includes token: {item!r}",
                hint="Use DOCUMENT or DOCUMENT_CORRESPONDENT",
            )
    append_query_value(params, "includes", include_vals or None)

    filter_keys = {k for k in params if k not in {"page", "size"}}
    if not filter_keys:
        raise EdmsClientError(
            code="filter_required",
            message="task search requires at least one TaskFilter field",
            hint="Pass task_text, document_reg_num, current_user_on_execution, …",
        )
    return params


class TasksClient:
    """Thin task API surface."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def search(self, *, bearer_token: str, params: dict[str, Any]) -> Any:
        """``GET api/task``."""
        response = await self._transport.request(
            "GET",
            "/api/task",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def list_for_document(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{documentId}/task`` — all tasks on one document."""
        doc = document_id.strip()
        if not doc or "*" in doc or "?" in doc:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id",
                hint="Take document_id from search_documents / get_document",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc}/task",
            bearer_token=bearer_token,
        )
        return response.json()

    async def my_work_stats(self, *, bearer_token: str, scope: str) -> Any:
        """``GET api/task/stat/user-{executor|control|author}``."""
        path_by_scope = {
            "executor": "/api/task/stat/user-executor",
            "control": "/api/task/stat/user-control",
            "author": "/api/task/stat/user-author",
        }
        path = path_by_scope.get(scope)
        if path is None:
            raise EdmsClientError(
                code="invalid_task_stats_scope",
                message=f"Unknown task scope={scope!r}",
                hint="Use executor|control|author (task entity has no smdo)",
            )
        response = await self._transport.request("GET", path, bearer_token=bearer_token)
        return response.json()

    async def get_by_id(self, *, bearer_token: str, document_id: str, task_id: str) -> Any:
        """``GET api/document/{documentId}/task/{id}`` — executors hardcoded."""
        doc = document_id.strip()
        tid = task_id.strip()
        if not doc or not tid:
            raise EdmsClientError(
                code="task_ids_required",
                message="document_id and task_id are required",
                hint="Take both ids from search_tasks hits (document_id on the hit)",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc}/task/{tid}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_by_id_all(self, *, bearer_token: str, document_id: str, task_id: str) -> Any:
        """``GET api/document/{documentId}/task/{id}/all`` — task + permissions."""
        doc = document_id.strip()
        tid = task_id.strip()
        if not doc or not tid:
            raise EdmsClientError(
                code="task_ids_required",
                message="document_id and task_id are required",
                hint="Take both ids from search_tasks hits",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc}/task/{tid}/all",
            bearer_token=bearer_token,
        )
        return response.json()
