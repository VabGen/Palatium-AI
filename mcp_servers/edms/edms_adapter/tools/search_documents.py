# mcp_servers/edms/edms_adapter/tools/search_documents.py

"""Tool: search_documents — full-search, /ext, or DocumentFilter list."""

from __future__ import annotations

from typing import Any, Literal

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.document_filter_json import (
    merge_document_query_params,
    parse_filter_json,
)
from mcp_servers.edms.edms_adapter.client.documents import (
    DocumentsClient,
    document_filter_params,
    has_structured_document_filters,
)
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_document_includes, parse_nonneg_int
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_EMPTY_QUERY,
    extract_total,
    normalize_document_hits,
)
from mcp_servers.edms.edms_adapter.client.saved_filters import (
    SavedFiltersClient,
    saved_filter_field_map,
)
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import EDMS_QUERY_MAX_CHARS

DocInArchive = Literal["BASE", "ARCHIVE", "ALL"]


async def search_documents(
    query: str = "",
    doc_in_archive: DocInArchive = "BASE",
    page: str = "0",
    size: str = "",
    category_constants: str = "",
    reg_number: str = "",
    out_reg_number: str = "",
    short_summary: str = "",
    document_type_ids: str = "",
    author_id: str = "",
    author_last_name: str = "",
    author_first_name: str = "",
    author_middle_name: str = "",
    correspondent_ids: str = "",
    correspondent_name: str = "",
    recipient_name: str = "",
    status: str = "",
    date_reg_start: str = "",
    date_reg_end: str = "",
    journal_id: str = "",
    create_date_start: str = "",
    create_date_end: str = "",
    author_current_user: str = "",
    task_executor_current_user: str = "",
    signing_current_user: str = "",
    agreement_current_user: str = "",
    filter_json: str = "",
    saved_filter_id: str = "",
    custom_view_id: str = "",
    includes: str = "",
) -> dict[str, Any]:
    """Search EDMS documents by free text, curated filters, and/or full filter_json."""
    cfg = config()
    q = query.strip()[:EDMS_QUERY_MAX_CHARS]
    structured = {
        "category_constants": category_constants,
        "reg_number": reg_number,
        "out_reg_number": out_reg_number,
        "short_summary": short_summary,
        "document_type_ids": document_type_ids,
        "author_id": author_id,
        "author_last_name": author_last_name,
        "author_first_name": author_first_name,
        "author_middle_name": author_middle_name,
        "correspondent_ids": correspondent_ids,
        "correspondent_name": correspondent_name,
        "recipient_name": recipient_name,
        "status": status,
        "date_reg_start": date_reg_start,
        "date_reg_end": date_reg_end,
        "journal_id": journal_id,
        "create_date_start": create_date_start,
        "create_date_end": create_date_end,
        "author_current_user": author_current_user,
        "task_executor_current_user": task_executor_current_user,
        "signing_current_user": signing_current_user,
        "agreement_current_user": agreement_current_user,
    }
    try:
        include_vals = parse_document_includes(includes)
    except EdmsClientError as exc:
        return as_tool_error(exc)
    flags = _search_flags(
        structured=structured,
        filter_json=filter_json,
        saved_filter_id=saved_filter_id,
        custom_view_id=custom_view_id,
        include_vals=include_vals,
        q=q,
    )
    use_structured = flags["use_structured"]
    use_filter_json = flags["use_filter_json"]
    use_saved = flags["use_saved"]
    use_view = flags["use_view"]
    use_includes = flags["use_includes"]
    use_filter = flags["use_filter"]
    params = _audit_params(
        q=q,
        doc_in_archive=doc_in_archive,
        page=page,
        size=size,
        structured=structured,
        filter_json=filter_json,
        saved_filter_id=saved_filter_id,
        custom_view_id=custom_view_id,
        use_filter_json=use_filter_json,
        use_saved=use_saved,
        use_view=use_view,
    )
    if use_includes:
        params["includes"] = ",".join(include_vals)
    audit_tool_call(tool="search_documents", principal="mcp", params=params, outcome="start")

    criterion_err = _criterion_error(
        q=q,
        use_filter=use_filter,
        use_includes=use_includes,
        use_structured=use_structured,
        use_filter_json=use_filter_json,
        use_saved=use_saved,
        use_view=use_view,
    )
    if criterion_err is not None:
        return criterion_err

    return await _execute_document_search(
        cfg=cfg,
        q=q,
        doc_in_archive=doc_in_archive,
        page=page,
        size=size,
        reg_number=reg_number,
        structured=structured,
        filter_json=filter_json,
        saved_filter_id=saved_filter_id,
        custom_view_id=custom_view_id,
        include_vals=include_vals,
        use_structured=use_structured,
        use_filter_json=use_filter_json,
        use_saved=use_saved,
        use_filter=use_filter,
        use_includes=use_includes,
        params=params,
    )


async def _execute_document_search(
    *,
    cfg: Any,
    q: str,
    doc_in_archive: DocInArchive,
    page: str,
    size: str,
    reg_number: str,
    structured: dict[str, str],
    filter_json: str,
    saved_filter_id: str,
    custom_view_id: str,
    include_vals: list[str],
    use_structured: bool,
    use_filter_json: bool,
    use_saved: bool,
    use_filter: bool,
    use_includes: bool,
    params: dict[str, object],
) -> dict[str, Any]:
    page_i = parse_nonneg_int(page, default=0, field_name="page")
    size_i = parse_nonneg_int(size, default=cfg.max_hits, field_name="size")
    if size_i <= 0:
        size_i = cfg.max_hits

    if not cfg.live:
        stub_q = q
        if not stub_q:
            stub_q = STUB_EMPTY_QUERY if not use_filter else (reg_number or "structured")
        source = (
            "document-filter"
            if use_includes
            else ("full-search-ext" if (q and use_filter) else ("document-filter" if use_filter else "full-search"))
        )
        return _stub_search(
            q=stub_q,
            doc_in_archive=doc_in_archive,
            max_hits=size_i,
            params=params,
            source=source,
        )

    transport = make_transport(cfg)
    client = DocumentsClient(transport)
    try:
        token = require_live_token(cfg)
        saved_map: dict[str, Any] = {}
        if use_saved:
            saved_raw = await SavedFiltersClient(transport).get_by_id(
                bearer_token=token,
                filter_id=saved_filter_id.strip(),
            )
            saved_map = saved_filter_field_map(saved_raw)
        raw, source = await _live_document_search(
            client,
            token=token,
            q=q,
            doc_in_archive=doc_in_archive,
            page_i=page_i,
            size_i=size_i,
            structured=structured,
            use_structured=use_structured,
            use_filter=use_filter,
            filter_json=filter_json,
            use_filter_json=use_filter_json,
            saved_map=saved_map,
            custom_view_id=custom_view_id.strip(),
            include_vals=include_vals,
        )
        hits = normalize_document_hits(
            raw,
            limit=size_i,
            title_max_chars=cfg.title_max_chars,
        )
        total = extract_total(raw, returned=len(hits))
        payload = _search_payload(
            q=q,
            doc_in_archive=doc_in_archive,
            source=source,
            hits=hits,
            total=total,
            size_i=size_i,
            page_i=page_i,
        )
        audit_tool_call(tool="search_documents", principal="user", params=params, outcome="ok")
        return payload
    except EdmsClientError as exc:
        audit_tool_call(tool="search_documents", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _search_payload(
    *,
    q: str,
    doc_in_archive: DocInArchive,
    source: str,
    hits: list[dict[str, Any]],
    total: int,
    size_i: int,
    page_i: int,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "stub": False,
        "tool": "search_documents",
        "query": q,
        "doc_in_archive": doc_in_archive,
        "source": source,
        "hits": hits,
        "total": total,
        "returned": len(hits),
        "truncated": total > len(hits) or len(hits) >= size_i,
        "max_hits": size_i,
        "page": page_i,
        "next_steps": (
            [
                "get_document",
                "list_document_attachments",
                "download_document_attachment",
                "archive_document",
            ]
            if hits
            else ["search_documents"]
        ),
    }
    if hits:
        payload["hydrate_hint"] = (
            "For details/analytics/actions call get_document(document_id) on each hit id; "
            "use list_document_attachments / download_document_attachment for files."
        )
    return payload


def _search_flags(
    *,
    structured: dict[str, str],
    filter_json: str,
    saved_filter_id: str,
    custom_view_id: str,
    include_vals: list[str],
    q: str,
) -> dict[str, bool]:
    """Route free-text to ``/api/full-search`` like Канцлер FE (alive 2026-12-04).

    ``includes`` only enriches DocumentFilter *list* rows — it must not divert a
    free-text ask onto ``GET /api/document`` (that path 500'd while FE
    ``/api/full-search?search=…`` returned 200).
    """
    _ = q  # free-text presence is applied in ``_live_document_search``, not here.
    use_structured = has_structured_document_filters(**structured)
    use_filter_json = bool(filter_json.strip())
    use_saved = bool(saved_filter_id.strip())
    use_view = bool(custom_view_id.strip())
    use_includes = bool(include_vals)
    # includes alone never opens the filter world — free-text stays on full-search.
    use_filter = use_structured or use_filter_json or use_saved or use_view
    return {
        "use_structured": use_structured,
        "use_filter_json": use_filter_json,
        "use_saved": use_saved,
        "use_view": use_view,
        "use_includes": use_includes,
        "use_filter": use_filter,
    }


def _criterion_error(
    *,
    q: str,
    use_filter: bool,
    use_includes: bool,
    use_structured: bool,
    use_filter_json: bool,
    use_saved: bool,
    use_view: bool,
) -> dict[str, Any] | None:
    if not q and not use_filter:
        return as_tool_error(
            EdmsClientError(
                code="criterion_required",
                message="Provide query, filter_json, saved_filter_id, custom_view_id, or structured filters",
                hint='e.g. query=… or filter_json={"regNumber":"…"} or saved_filter_id=…',
            )
        )
    if use_includes and not q and not (use_structured or use_filter_json or use_saved or use_view):
        return as_tool_error(
            EdmsClientError(
                code="criterion_required",
                message="includes expands nested models on a search; provide query or filters too",
                hint="e.g. query=договор&includes=CORRESPONDENT,DOCUMENT_TYPE",
            )
        )
    return None


def _audit_params(
    *,
    q: str,
    doc_in_archive: DocInArchive,
    page: str,
    size: str,
    structured: dict[str, str],
    filter_json: str,
    saved_filter_id: str,
    custom_view_id: str,
    use_filter_json: bool,
    use_saved: bool,
    use_view: bool,
) -> dict[str, object]:
    params: dict[str, object] = {
        "query": q,
        "doc_in_archive": doc_in_archive,
        "page": page,
        "size": size,
        **{k: v for k, v in structured.items() if (v or "").strip()},
    }
    if use_filter_json:
        params["filter_json_chars"] = len(filter_json.strip())
    if use_saved:
        params["saved_filter_id"] = saved_filter_id.strip()
    if use_view:
        params["custom_view_id"] = custom_view_id.strip()
    return params


def _build_filter_params(
    *,
    q: str,
    doc_in_archive: DocInArchive,
    page_i: int,
    size_i: int,
    structured: dict[str, str],
    use_structured: bool,
    filter_json: str,
    use_filter_json: bool,
    saved_map: dict[str, Any] | None,
    include_vals: list[str] | None = None,
) -> dict[str, Any]:
    json_params = parse_filter_json(filter_json) if use_filter_json else {}
    if saved_map:
        json_params = merge_document_query_params(base=saved_map, filter_json_params=json_params)
    curated: dict[str, Any] = {
        "page": page_i,
        "size": size_i,
        "full": "false",
        "docInArchive": doc_in_archive,
    }
    if use_structured:
        curated = document_filter_params(
            query=q,
            doc_in_archive=doc_in_archive,
            page=page_i,
            size=size_i,
            **structured,
        )
    elif q and "shortSummary" not in json_params:
        curated["shortSummary"] = q
    filter_params = merge_document_query_params(base=curated, filter_json_params=json_params)
    filter_params["page"] = page_i
    filter_params["size"] = size_i
    filter_params.setdefault("docInArchive", doc_in_archive)
    if include_vals:
        filter_params["includes"] = include_vals
    return filter_params


async def _query_only_search(
    client: DocumentsClient,
    *,
    token: str,
    q: str,
    doc_in_archive: DocInArchive,
    page_i: int,
    size_i: int,
) -> tuple[Any, str]:
    try:
        raw = await client.full_search(
            bearer_token=token,
            search=q,
            doc_in_archive=doc_in_archive,
            page=page_i,
            size=size_i,
        )
        return raw, "full-search"
    except EdmsClientError as exc:
        if exc.status_code not in {404, 503}:
            raise
        raw = await client.list_documents(
            bearer_token=token,
            search=q,
            page=page_i,
            size=size_i,
        )
        return raw, "document-list-fallback"


async def _filtered_document_search(
    client: DocumentsClient,
    *,
    token: str,
    q: str,
    filter_params: dict[str, Any],
    saved_map: dict[str, Any] | None,
    custom_view_id: str,
    prefer_list_includes: bool = False,
) -> tuple[Any, str]:
    if custom_view_id:
        raw = await client.list_view_entries(
            bearer_token=token,
            view_id=custom_view_id,
            params=dict(filter_params),
        )
        return raw, "document-view"
    # HTTP ``includes`` is a DocumentFilter list feature — skip OpenSearch /ext.
    if prefer_list_includes or not q:
        raw = await client.list_documents_filtered(bearer_token=token, params=filter_params)
        if prefer_list_includes:
            return raw, "document-filter-includes"
        return raw, "saved-filter" if saved_map else "document-filter"
    try:
        ext_params = dict(filter_params)
        ext_params.pop("full", None)
        ext_params.pop("includes", None)
        if not ext_params.get("shortSummary"):
            ext_params["shortSummary"] = q
        raw = await client.full_search_ext(bearer_token=token, params=ext_params)
        return raw, "full-search-ext"
    except EdmsClientError as exc:
        if exc.status_code not in {404, 503}:
            raise
        raw = await client.list_documents_filtered(bearer_token=token, params=filter_params)
        return raw, "document-filter-fallback"


async def _live_document_search(
    client: DocumentsClient,
    *,
    token: str,
    q: str,
    doc_in_archive: DocInArchive,
    page_i: int,
    size_i: int,
    structured: dict[str, str],
    use_structured: bool,
    use_filter: bool,
    filter_json: str,
    use_filter_json: bool,
    saved_map: dict[str, Any] | None = None,
    custom_view_id: str = "",
    include_vals: list[str] | None = None,
) -> tuple[Any, str]:
    """Dispatch full-search /ext / document-filter / view / saved filter."""
    if not use_filter:
        return await _query_only_search(
            client,
            token=token,
            q=q,
            doc_in_archive=doc_in_archive,
            page_i=page_i,
            size_i=size_i,
        )
    # Free-text + filters → OpenSearch /ext (playbook). includes only on pure list.
    prefer_list = bool(include_vals) and not q
    filter_params = _build_filter_params(
        q=q,
        doc_in_archive=doc_in_archive,
        page_i=page_i,
        size_i=size_i,
        structured=structured,
        use_structured=use_structured,
        filter_json=filter_json,
        use_filter_json=use_filter_json,
        saved_map=saved_map,
        include_vals=include_vals if prefer_list else None,
    )
    return await _filtered_document_search(
        client,
        token=token,
        q=q,
        filter_params=filter_params,
        saved_map=saved_map,
        custom_view_id=custom_view_id,
        prefer_list_includes=prefer_list,
    )


def _stub_search(
    *,
    q: str,
    doc_in_archive: DocInArchive,
    max_hits: int,
    params: dict[str, object],
    source: str,
) -> dict[str, Any]:
    """Stub read path: happy hit, or deterministic empty via ``STUB_EMPTY_QUERY``."""
    if q == STUB_EMPTY_QUERY:
        payload: dict[str, Any] = {
            "stub": True,
            "tool": "search_documents",
            "query": q,
            "doc_in_archive": doc_in_archive,
            "source": source,
            "hits": [],
            "total": 0,
            "returned": 0,
            "truncated": False,
            "max_hits": max_hits,
            "next_steps": ["search_documents"],
        }
        audit_tool_call(tool="search_documents", principal="stub", params=params, outcome="empty")
        return payload
    hits = [
        {
            "document_id": "stub-doc-1",
            "title": f"Match for: {q[:80]}",
            "score": 0.91,
            "doc_in_archive": doc_in_archive,
            "reg_number": "STUB-1",
        },
    ][:max_hits]
    payload = {
        "stub": True,
        "tool": "search_documents",
        "query": q,
        "doc_in_archive": doc_in_archive,
        "source": source,
        "hits": hits,
        "total": len(hits),
        "returned": len(hits),
        "truncated": True,
        "max_hits": max_hits,
        "next_steps": [
            "get_document",
            "list_document_attachments",
            "download_document_attachment",
            "archive_document",
        ],
        "hydrate_hint": (
            "For details/analytics/actions call get_document(document_id) on each hit id; "
            "use list_document_attachments / download_document_attachment for files."
        ),
    }
    audit_tool_call(tool="search_documents", principal="stub", params=params, outcome="ok")
    return payload
