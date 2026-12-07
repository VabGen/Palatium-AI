# mcp_servers/edms/edms_adapter/tools/list_document_facets.py

"""Tool: list_document_facets — year/status/recipient/status_group."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.document_filter_json import (
    merge_document_query_params,
    parse_filter_json,
)
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_doc_categories, parse_document_statuses
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport

_FACETS = frozenset({"year", "status", "recipient", "status_group"})
_MAX_ITEMS = 100


async def list_document_facets(
    facet: str,
    category_constants: str = "",
    exclude_statuses: str = "",
    filter_json: str = "",
) -> dict[str, Any]:
    """Return one document facet list for analytics / filter UI."""
    cfg = config()
    name = facet.strip().lower().replace("-", "_")
    params: dict[str, object] = {
        "facet": name,
        "category_constants": category_constants,
        "exclude_statuses": exclude_statuses,
    }
    audit_tool_call(tool="list_document_facets", principal="mcp", params=params, outcome="start")
    if name not in _FACETS:
        return as_tool_error(
            EdmsClientError(
                code="invalid_facet",
                message=f"Unknown facet={facet!r}",
                hint="Use year|status|recipient|status_group",
            )
        )

    if not cfg.live:
        return _stub(name=name, params=params)

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        query: dict[str, Any] = {}
        cats = parse_doc_categories(category_constants)
        if cats:
            query["categoryConstants"] = cats
        excl = parse_document_statuses(exclude_statuses)
        if excl:
            query["excludeStatuses"] = excl
        if filter_json.strip():
            query = merge_document_query_params(
                base=query,
                filter_json_params=parse_filter_json(filter_json),
            )
        raw = await DocumentsClient(transport).document_facet(
            bearer_token=token,
            facet=name,
            params=query,
        )
        values = _normalize_facet(name, raw, title_max=cfg.title_max_chars)
        payload = {
            "stub": False,
            "tool": "list_document_facets",
            "facet": name,
            "values": values,
            "returned": len(values),
            "truncated": len(values) >= _MAX_ITEMS,
            "next_steps": ["search_documents", "get_my_work_stats"],
            "notes": (
                "status_group counts are current-user execution slice (SED forces processExecutorCurrentUser)"
                if name == "status_group"
                else None
            ),
        }
        if payload["notes"] is None:
            del payload["notes"]
        audit_tool_call(tool="list_document_facets", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="list_document_facets", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _normalize_year_facet(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for item in raw[:_MAX_ITEMS]:
        if isinstance(item, int):
            out.append(item)
        elif isinstance(item, str) and item.isdigit():
            out.append(int(item))
    return out


def _normalize_recipient_facet(raw: Any, *, title_max: int) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    hits: list[dict[str, str]] = []
    for item in raw[:_MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        rid = item.get("id")
        if rid is None:
            continue
        hits.append(
            {
                "id": str(rid),
                "name": truncate_text(item.get("name") or "", max_chars=title_max),
            }
        )
    return hits


def _normalize_status_group_facet(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    groups: list[dict[str, Any]] = []
    for item in raw[:_MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status is None:
            continue
        entry: dict[str, Any] = {"status": str(status)}
        count = item.get("count")
        if isinstance(count, int):
            entry["count"] = count
        groups.append(entry)
    return groups


def _normalize_facet(name: str, raw: Any, *, title_max: int) -> list[Any]:
    if name == "year":
        return _normalize_year_facet(raw)
    if name == "status":
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw[:_MAX_ITEMS] if item is not None]
    if name == "recipient":
        return _normalize_recipient_facet(raw, title_max=title_max)
    return _normalize_status_group_facet(raw)


def _stub(*, name: str, params: dict[str, object]) -> dict[str, Any]:
    values: list[Any]
    if name == "year":
        values = [2025, 2026]
    elif name == "status":
        values = ["REGISTERED", "EXECUTION"]
    elif name == "recipient":
        values = [{"id": "stub-r1", "name": "Stub recipient"}]
    else:
        values = [{"status": "EXECUTION", "count": 3}]
    payload = {
        "stub": True,
        "tool": "list_document_facets",
        "facet": name,
        "values": values,
        "returned": len(values),
        "truncated": False,
        "next_steps": ["search_documents"],
    }
    audit_tool_call(tool="list_document_facets", principal="stub", params=params, outcome="ok")
    return payload
