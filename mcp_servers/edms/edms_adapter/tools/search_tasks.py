# mcp_servers/edms/edms_adapter/tools/search_tasks.py

"""Tool: search_tasks — GET api/task + HTTP TaskFilter."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_nonneg_int
from mcp_servers.edms.edms_adapter.client.normalize import extract_total, normalize_task_hits
from mcp_servers.edms.edms_adapter.client.tasks import TasksClient, task_filter_params
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_MAX = 10


async def search_tasks(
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
    page: str = "0",
    size: str = "",
) -> dict[str, Any]:
    """Search SED tasks by HTTP TaskFilter fields."""
    cfg = config()
    params: dict[str, object] = {
        "task_text": task_text,
        "document_reg_num": document_reg_num,
        "task_status": task_status,
        "page": page,
        "size": size,
    }
    audit_tool_call(tool="search_tasks", principal="mcp", params=params, outcome="start")

    page_i = parse_nonneg_int(page, default=0, field_name="page")
    size_i = parse_nonneg_int(size, default=_MAX, field_name="size")
    if size_i <= 0:
        size_i = _MAX

    try:
        filter_params = task_filter_params(
            task_text=task_text,
            document_reg_num=document_reg_num,
            task_status=task_status,
            executor_first_name=executor_first_name,
            executor_last_name=executor_last_name,
            executor_middle_name=executor_middle_name,
            current_user_author=current_user_author,
            current_user_on_control=current_user_on_control,
            current_user_on_execution=current_user_on_execution,
            current_user_expires_task=current_user_expires_task,
            current_user_overdue=current_user_overdue,
            current_user_endless=current_user_endless,
            fetch_executors=fetch_executors,
            includes=includes,
            page=page_i,
            size=size_i,
        )
    except EdmsClientError as exc:
        return as_tool_error(exc)

    if not cfg.live:
        return _stub_search(task_text=task_text or document_reg_num or "task", params=params)

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await TasksClient(transport).search(bearer_token=token, params=filter_params)
        hits = normalize_task_hits(raw, limit=size_i, title_max_chars=cfg.title_max_chars)
        total = extract_total(raw, returned=len(hits))
        payload = {
            "stub": False,
            "tool": "search_tasks",
            "hits": hits,
            "total": total,
            "returned": len(hits),
            "truncated": total > len(hits) or len(hits) >= size_i,
            "page": page_i,
            "next_steps": (["get_task", "get_document", "search_documents"] if hits else ["search_tasks"]),
            "hydrate_hint": (
                "For task details call get_task(document_id, task_id) using both ids from the hit." if hits else None
            ),
        }
        if payload["hydrate_hint"] is None:
            del payload["hydrate_hint"]
        audit_tool_call(tool="search_tasks", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="search_tasks", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _stub_search(*, task_text: str, params: dict[str, object]) -> dict[str, Any]:
    if task_text == "__empty__":
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "search_tasks",
            "hits": [],
            "total": 0,
            "returned": 0,
            "truncated": False,
            "next_steps": ["search_tasks"],
        }
        audit_tool_call(tool="search_tasks", principal="stub", params=params, outcome="empty")
        return payload
    hits = [
        {
            "task_id": "stub-task-1",
            "text": f"Stub task for {task_text[:60]}",
            "status": "ON_EXECUTION",
            "document_id": "stub-doc-1",
        }
    ]
    payload = {
        "stub": True,
        "tool": "search_tasks",
        "hits": hits,
        "total": 1,
        "returned": 1,
        "truncated": False,
        "next_steps": ["get_task", "get_document", "search_documents"],
        "hydrate_hint": "For task details call get_task(document_id, task_id) using both ids from the hit.",
    }
    audit_tool_call(tool="search_tasks", principal="stub", params=params, outcome="ok")
    return payload
