# mcp_servers/edms/edms_adapter/tools/get_my_queue_counts.py

"""Tool: get_my_queue_counts — GET api/count/document|task/... home counters."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import summarize_queue_count
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_METRICS = frozenset(
    {
        "introduction",
        "additional_agreement",
        "control",
        "in_work",
        "task_on_execution",
        "task_on_control",
        "task_overdue",
        "task_expires",
        "task_date_request",
    }
)


async def get_my_queue_counts(metric: str = "in_work") -> dict[str, Any]:
    """Home queue counter for one SED metric (document/task folders)."""
    cfg = config()
    metric_norm = (metric or "in_work").strip().lower()
    params: dict[str, object] = {"metric": metric_norm}
    audit_tool_call(tool="get_my_queue_counts", principal="mcp", params=params, outcome="start")
    if metric_norm not in _METRICS:
        return as_tool_error(
            EdmsClientError(
                code="invalid_queue_metric",
                message=f"Unknown metric={metric!r}",
                hint=(
                    "Use introduction|additional_agreement|control|in_work|"
                    "task_on_execution|task_on_control|task_overdue|task_expires|task_date_request"
                ),
            )
        )

    if not cfg.live:
        payload = {
            "stub": True,
            "tool": "get_my_queue_counts",
            "metric": metric_norm,
            "counts": {"count": 3},
            "next_steps": ["search_documents", "search_tasks", "get_my_work_stats"],
        }
        audit_tool_call(tool="get_my_queue_counts", principal="stub", params=params, outcome="ok")
        return payload

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).queue_count(bearer_token=token, metric=metric_norm)
        payload = {
            "stub": False,
            "tool": "get_my_queue_counts",
            "metric": metric_norm,
            "counts": summarize_queue_count(raw),
            "next_steps": ["search_documents", "search_tasks", "get_my_work_stats"],
        }
        audit_tool_call(tool="get_my_queue_counts", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="get_my_queue_counts", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()
