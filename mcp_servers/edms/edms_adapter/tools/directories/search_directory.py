# mcp_servers/edms/edms_adapter/tools/directories/search_directory.py

"""Tool: search_directory — GET SED catalog by DirectorySpec id."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.directories import DirectoriesClient, detail_base_path
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_EMPTY_QUERY,
    clamp_page_size,
    extract_items,
    extract_total,
    truncate_text,
)
from mcp_servers.edms.edms_adapter.directories.registry import allowed_directory_ids, by_id
from mcp_servers.edms.edms_adapter.directories.types import DirectorySpec
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_DIRECTORY_ID_MAX_CHARS,
    EDMS_DIRECTORY_SEARCH_MAX_CHARS,
    EDMS_DOC_CATEGORY_CONST_MAX_CHARS,
    EDMS_FILTER_ID_MAX_CHARS,
)

_MATCH_LIST = frozenset({"", "list"})
_MATCH_FTS = frozenset({"fts"})


def _parse_nonneg_int(raw: str, *, default: int, field_name: str) -> int:
    text = (raw or "").strip()
    if not text:
        return default
    if not text.isdigit():
        raise EdmsClientError(
            code="invalid_page_param",
            message=f"{field_name} must be a non-negative integer string",
            hint=f"Pass {field_name}=0 for the first page",
        )
    return int(text)


def normalize_directory_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int,
) -> list[dict[str, Any]]:
    """Map SliceDto/list item to ``{id, name, …}`` without inventing ids."""
    hits: list[dict[str, Any]] = []
    for item in extract_items(raw)[:limit]:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if item_id is None:
            continue
        name = (
            item.get("name")
            or item.get("typeName")
            or item.get("deliveryName")
            or item.get("journalName")
            or item.get("nameRegion")
            or item.get("languageCode")
            or item.get("fullPostName")
            or ""
        )
        hit: dict[str, Any] = {
            "id": str(item_id),
            "name": truncate_text(name, max_chars=title_max_chars),
        }
        code = item.get("code") or item.get("codeRegion") or item.get("systemName")
        if code is not None and str(code).strip():
            hit["code"] = truncate_text(code, max_chars=title_max_chars)
        active = item.get("active")
        if isinstance(active, bool):
            hit["active"] = active
        hits.append(hit)
    return hits


def _normalize_match_mode(raw: str) -> str:
    mode = raw.strip().lower()
    if mode in _MATCH_LIST:
        return "list"
    if mode in _MATCH_FTS:
        return "fts"
    raise EdmsClientError(
        code="invalid_match_mode",
        message="match_mode must be empty|list|fts",
        hint="fts = top-1 /fts-name; default list = paginated catalog search",
        allowed=("list", "fts"),
    )


async def search_directory(
    directory_id: str,
    search: str = "",
    page: str = "0",
    size: str = "20",
    doc_category_const: str = "",
    parent_id: str = "",
    match_mode: str = "",
) -> dict[str, Any]:
    """Search one SED directory catalog by registry id (list or FTS top-1)."""
    cfg = config()
    dir_id = directory_id.strip()[:EDMS_DIRECTORY_ID_MAX_CHARS]
    q = search.strip()[:EDMS_DIRECTORY_SEARCH_MAX_CHARS]
    doc_cat = doc_category_const.strip()[:EDMS_DOC_CATEGORY_CONST_MAX_CHARS]
    parent = parent_id.strip()[:EDMS_FILTER_ID_MAX_CHARS]
    params: dict[str, object] = {
        "directory_id": dir_id,
        "search": q,
        "page": page,
        "size": size,
        "doc_category_const": doc_cat,
        "parent_id": parent,
        "match_mode": match_mode.strip(),
    }
    audit_tool_call(tool="search_directory", principal="mcp", params=params, outcome="start")

    if not dir_id:
        raise ValueError("directory_id is required")

    spec = by_id(dir_id)
    if spec is None:
        payload = {
            "stub": not cfg.live,
            "tool": "search_directory",
            "error": True,
            "code": "unknown_directory",
            "message": f"Unknown directory_id {dir_id!r}",
            "hint": "Call list_directories and use an id from the catalog",
            "allowed": list(allowed_directory_ids()),
            "hits": [],
            "next_steps": ["list_directories"],
        }
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome="unknown_directory")
        return payload

    try:
        mode = _normalize_match_mode(match_mode)
        page_i = _parse_nonneg_int(page, default=0, field_name="page")
        size_i = clamp_page_size(_parse_nonneg_int(size, default=20, field_name="size"), default=20)
    except EdmsClientError as exc:
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)

    if mode == "fts":
        return await _run_fts(
            spec=spec,
            q=q,
            parent=parent,
            params=params,
            live=cfg.live,
            title_max_chars=cfg.title_max_chars,
        )

    if not cfg.live:
        return _stub_search(
            spec_id=spec.id.value,
            q=q,
            params=params,
            size=size_i,
            parent_id=parent,
            match_mode="list",
        )

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DirectoriesClient(transport).search(
            spec,
            bearer_token=token,
            search=q,
            page=page_i,
            size=size_i,
            doc_category_const=doc_cat,
            parent_id=parent,
        )
        hits = normalize_directory_hits(raw, limit=size_i, title_max_chars=cfg.title_max_chars)
        total = extract_total(raw, returned=len(hits))
        next_steps = _next_steps_for(spec.id.value, hits=bool(hits), parent_id=parent, match_mode="list")
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "search_directory",
            "directory_id": spec.id.value,
            "path": spec.path,
            "match_mode": "list",
            "parent_id": parent or None,
            "search": q or None,
            "hits": hits,
            "total": total,
            "returned": len(hits),
            "truncated": total > len(hits) or len(hits) >= size_i,
            "next_steps": next_steps,
        }
        if hits:
            payload["hydrate_hint"] = _hydrate_hint(spec.id.value, parent_id=parent)
        elif q:
            payload["resolve_hint"] = _resolve_miss_hint(spec)
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


async def _run_fts(
    *,
    spec: DirectorySpec,
    q: str,
    parent: str,
    params: dict[str, object],
    live: bool,
    title_max_chars: int,
) -> dict[str, Any]:
    if parent:
        err = EdmsClientError(
            code="fts_parent_unsupported",
            message="match_mode=fts cannot combine with parent_id",
            hint="FTS is top-1 by name on the catalog base; use list mode for hierarchy drill-down",
        )
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome=err.code)
        return as_tool_error(err)
    if not spec.supports_fts_name:
        err = EdmsClientError(
            code="fts_unsupported",
            message=f"directory_id={spec.id.value} has no /fts-name endpoint",
            hint="Use match_mode=list; check list_directories.supports_fts_name",
        )
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome=err.code)
        return as_tool_error(err)
    if not q:
        err = EdmsClientError(
            code="fts_query_required",
            message="match_mode=fts requires a non-empty search query",
            hint="Pass the exact name extracted from the document/email",
        )
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome=err.code)
        return as_tool_error(err)

    if not live:
        return _stub_search(
            spec_id=spec.id.value,
            q=q,
            params=params,
            size=1,
            parent_id="",
            match_mode="fts",
        )

    cfg = config()
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        try:
            raw = await DirectoriesClient(transport).search_fts_top_by_name(spec, bearer_token=token, query=q)
        except EdmsClientError as exc:
            if exc.code == "sed_not_found":
                payload = _empty_fts_payload(spec, q=q)
                audit_tool_call(tool="search_directory", principal="user", params=params, outcome="fts_miss")
                return payload
            audit_tool_call(tool="search_directory", principal="user", params=params, outcome=exc.code)
            return as_tool_error(exc)
        # SoT returns a single DTO object, not a Slice.
        wrapped = [raw] if isinstance(raw, dict) else raw
        hits = normalize_directory_hits(wrapped, limit=1, title_max_chars=title_max_chars)
        payload = {
            "stub": False,
            "tool": "search_directory",
            "directory_id": spec.id.value,
            "path": f"{detail_base_path(spec)}/fts-name",
            "match_mode": "fts",
            "search": q,
            "hits": hits,
            "total": len(hits),
            "returned": len(hits),
            "truncated": False,
            "next_steps": _next_steps_for(spec.id.value, hits=bool(hits), parent_id="", match_mode="fts"),
        }
        if hits:
            payload["hydrate_hint"] = _hydrate_hint(spec.id.value, parent_id="")
        audit_tool_call(tool="search_directory", principal="user", params=params, outcome="ok")
        return payload
    finally:
        if owns_transport():
            await transport.aclose()


def _empty_fts_payload(spec: DirectorySpec, *, q: str) -> dict[str, Any]:
    return {
        "stub": False,
        "tool": "search_directory",
        "directory_id": spec.id.value,
        "match_mode": "fts",
        "search": q,
        "hits": [],
        "total": 0,
        "returned": 0,
        "truncated": False,
        "next_steps": ["search_directory", "list_directories"],
        "resolve_hint": _resolve_miss_hint(spec),
    }


def _resolve_miss_hint(spec: DirectorySpec) -> str:
    base = (
        "No catalog hit — do not invent ids. Retry search_directory with match_mode=list "
        "for candidates, or ask the user to pick/create the entry."
    )
    if spec.id.value == "correspondent":
        return f"{base} After confirm, Host HITL → create_correspondent(name, code); never auto-create."
    if spec.supports_fts_name:
        return (
            f"{base} Creating a missing {spec.id.value} in SED is write+HITL "
            "(never auto-create; only correspondent create is wired now)."
        )
    return base


def _next_steps_for(spec_id: str, *, hits: bool, parent_id: str, match_mode: str) -> list[str]:
    if not hits:
        steps = ["search_directory", "list_directories"]
        if match_mode == "fts":
            steps.insert(0, "search_directory")  # list fallback
        return steps
    if spec_id == "departments_roots":
        steps = ["get_directory_item", "list_department_employees", "search_directory"]
        if not parent_id and match_mode == "list":
            steps.insert(1, "search_directory")  # drill with parent_id
        return steps
    if spec_id == "subject_parents" and not parent_id:
        return ["search_directory", "get_directory_item", "search_documents"]
    return ["get_directory_item", "search_documents", "get_document"]


def _hydrate_hint(spec_id: str, *, parent_id: str) -> str:
    if spec_id in {"subject_parents", "departments_roots"} and not parent_id:
        return (
            "Drill children with search_directory(directory_id, parent_id=hit.id); "
            "then get_directory_item. employees* → get_employee; "
            "departments → list_department_employees(department_id)."
        )
    return "For full entry call get_directory_item(directory_id, item_id); employees* catalogs use get_employee instead."


def _stub_search(
    *,
    spec_id: str,
    q: str,
    params: dict[str, object],
    size: int,
    parent_id: str = "",
    match_mode: str = "list",
) -> dict[str, Any]:
    if q == STUB_EMPTY_QUERY:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "search_directory",
            "directory_id": spec_id,
            "match_mode": match_mode,
            "parent_id": parent_id or None,
            "search": q,
            "hits": [],
            "total": 0,
            "returned": 0,
            "truncated": False,
            "next_steps": ["list_directories", "search_directory"],
            "resolve_hint": ("No catalog hit — do not invent ids. Ask user to pick/create (create=write+HITL later)."),
        }
        audit_tool_call(tool="search_directory", principal="stub", params=params, outcome="empty")
        return payload
    label = f"child of {parent_id}" if parent_id else (q or "all")
    if match_mode == "fts":
        label = f"fts:{q}"
    hits = [
        {
            "id": f"stub-{spec_id}-1",
            "name": f"Stub {spec_id} match for {label[:60]}",
        },
    ][:size]
    payload = {
        "stub": True,
        "tool": "search_directory",
        "directory_id": spec_id,
        "match_mode": match_mode,
        "parent_id": parent_id or None,
        "search": q or None,
        "hits": hits,
        "total": len(hits),
        "returned": len(hits),
        "truncated": False,
        "next_steps": _next_steps_for(spec_id, hits=True, parent_id=parent_id, match_mode=match_mode),
        "hydrate_hint": _hydrate_hint(spec_id, parent_id=parent_id),
    }
    audit_tool_call(tool="search_directory", principal="stub", params=params, outcome="ok")
    return payload
