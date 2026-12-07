# mcp_servers/edms/edms_adapter/client/documents.py

"""Document search / get / archive against JavaEdms SoT endpoints."""

from __future__ import annotations

import uuid

from typing import Any, Literal

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import (
    append_query_value,
    parse_doc_categories,
    parse_document_includes,
    parse_document_statuses,
    parse_int_ids,
    parse_optional_bool,
    parse_uuid_list,
)
from mcp_servers.edms.edms_adapter.client.normalize import (
    EDMS_PAGE_SIZE_DEFAULT,
    clamp_page_size,
)
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import assert_write_http_ok

DocInArchive = Literal["BASE", "ARCHIVE", "ALL"]
_ALLOWED_ARCHIVE = ("BASE", "ARCHIVE", "ALL")


def _exact_document_id(document_id: str) -> str:
    """Fail-closed exact document id (no wildcards / empty)."""
    doc_id = document_id.strip()
    if not doc_id or "*" in doc_id or "?" in doc_id:
        raise EdmsClientError(
            code="invalid_document_id",
            message="document_id must be an exact id",
            hint="Take document_id from search_documents / get_document",
        )
    return doc_id


def _exact_uuid_field(
    value: str,
    *,
    label: str,
    hint: str = "Take exact ids from SED hits; never invent",
) -> str:
    """Fail-closed UUID path/body field (no wildcards / empty)."""
    cleaned = value.strip()
    if not cleaned or "*" in cleaned or "?" in cleaned:
        raise EdmsClientError(
            code=f"invalid_{label}",
            message=f"{label} must be an exact UUID",
            hint=hint,
        )
    try:
        uuid.UUID(cleaned)
    except ValueError as exc:
        raise EdmsClientError(
            code=f"invalid_{label}",
            message=f"{label} must be a UUID",
            hint=hint,
        ) from exc
    return cleaned


# Tool fields that force GET api/document (FE advanced search path).
_STRUCTURED_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "category_constants",
        "reg_number",
        "out_reg_number",
        "short_summary",
        "document_type_ids",
        "author_id",
        "author_last_name",
        "author_first_name",
        "author_middle_name",
        "correspondent_ids",
        "correspondent_name",
        "recipient_name",
        "status",
        "date_reg_start",
        "date_reg_end",
        "journal_id",
        "create_date_start",
        "create_date_end",
        "author_current_user",
        "task_executor_current_user",
        "signing_current_user",
        "agreement_current_user",
    }
)


def has_structured_document_filters(**fields: str) -> bool:
    """True when any curated DocumentFilter field is non-empty."""
    return any((fields.get(name) or "").strip() for name in _STRUCTURED_FIELD_NAMES)


def full_search_params(
    *,
    search: str,
    doc_in_archive: DocInArchive,
    page: int = 0,
    size: int = EDMS_PAGE_SIZE_DEFAULT,
) -> dict[str, Any]:
    """Query params for ``GET api/full-search`` (JavaEdms FullSearchController)."""
    if doc_in_archive not in _ALLOWED_ARCHIVE:
        raise EdmsClientError(
            code="invalid_doc_in_archive",
            message=f"doc_in_archive={doc_in_archive!r} is invalid",
            hint="Use BASE, ARCHIVE, or ALL",
            allowed=_ALLOWED_ARCHIVE,
        )
    q = search.strip()
    if not q:
        raise EdmsClientError(
            code="query_required",
            message="search query is required",
            hint="Provide a non-empty query string",
        )
    if page < 0:
        raise EdmsClientError(
            code="invalid_page",
            message="page must be >= 0",
            hint="Use page=0 for the first page",
        )
    return {
        "search": q,
        "docInArchive": doc_in_archive,
        "page": page,
        "size": clamp_page_size(size),
        # FE quick search (FullSearchController) always sorts newest-first.
        "sort": "createDate,DESC",
    }


def document_list_fallback_params(
    *,
    search: str,
    page: int = 0,
    size: int = EDMS_PAGE_SIZE_DEFAULT,
) -> dict[str, Any]:
    """Conservative fallback for ``GET api/document`` when OpenSearch is off."""
    q = search.strip()
    if not q:
        raise EdmsClientError(
            code="query_required",
            message="search query is required",
            hint="Provide a non-empty query string",
        )
    if page < 0:
        raise EdmsClientError(
            code="invalid_page",
            message="page must be >= 0",
            hint="Use page=0 for the first page",
        )
    return {
        "shortSummary": q,
        "page": page,
        "size": clamp_page_size(size),
        "full": "false",
    }


def document_filter_params(
    *,
    query: str = "",
    doc_in_archive: DocInArchive = "BASE",
    page: int = 0,
    size: int = EDMS_PAGE_SIZE_DEFAULT,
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
    includes: str = "",
) -> dict[str, Any]:
    """Build ``GET api/document`` query from curated DocumentFilter subset (FE advanced search)."""
    if doc_in_archive not in _ALLOWED_ARCHIVE:
        raise EdmsClientError(
            code="invalid_doc_in_archive",
            message=f"doc_in_archive={doc_in_archive!r} is invalid",
            hint="Use BASE, ARCHIVE, or ALL",
            allowed=_ALLOWED_ARCHIVE,
        )
    if page < 0:
        raise EdmsClientError(
            code="invalid_page",
            message="page must be >= 0",
            hint="Use page=0 for the first page",
        )

    params: dict[str, Any] = {
        "page": page,
        "size": clamp_page_size(size),
        "full": "false",
        "docInArchive": doc_in_archive,
    }

    summary = (short_summary or "").strip() or (query or "").strip()
    append_query_value(params, "shortSummary", summary)
    append_query_value(params, "regNumber", reg_number.strip())
    append_query_value(params, "outRegNumber", out_reg_number.strip())
    append_query_value(params, "authorId", author_id.strip())
    append_query_value(params, "authorLastName", author_last_name.strip())
    append_query_value(params, "authorFirstName", author_first_name.strip())
    append_query_value(params, "authorMiddleName", author_middle_name.strip())
    append_query_value(params, "correspondentName", correspondent_name.strip())
    append_query_value(params, "recipientName", recipient_name.strip())
    append_query_value(params, "dateRegStart", date_reg_start.strip())
    append_query_value(params, "dateRegEnd", date_reg_end.strip())
    append_query_value(params, "journalId", journal_id.strip())
    append_query_value(params, "createDateStart", create_date_start.strip())
    append_query_value(params, "createDateEnd", create_date_end.strip())

    cats = parse_doc_categories(category_constants)
    append_query_value(params, "categoryConstants", cats or None)
    type_ids = parse_int_ids(document_type_ids, field_name="document_type_ids")
    append_query_value(params, "documentTypeIds", type_ids or None)
    corr_ids = parse_uuid_list(correspondent_ids)
    append_query_value(params, "correspondentIds", corr_ids or None)
    statuses = parse_document_statuses(status)
    append_query_value(params, "status", statuses or None)
    include_vals = parse_document_includes(includes)
    append_query_value(params, "includes", include_vals or None)

    for key, raw in (
        ("authorCurrentUser", author_current_user),
        ("taskExecutorCurrentUser", task_executor_current_user),
        ("signingCurrentUser", signing_current_user),
        ("agreementCurrentUser", agreement_current_user),
    ):
        flag = parse_optional_bool(raw, field_name=key)
        if flag is not None:
            params[key] = flag

    # Must have at least one filter besides paging/archive/full/includes.
    # includes alone is not a search criterion — caller must pass query or other filters.
    filter_keys = {k for k in params if k not in {"page", "size", "full", "docInArchive", "includes"}}
    if not filter_keys:
        raise EdmsClientError(
            code="filter_required",
            message="structured document search requires at least one filter field",
            hint="Pass reg_number, category_constants, query/short_summary, author_*, …",
        )
    return params


class DocumentsClient:
    """Thin document API surface (no God-client)."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def full_search(
        self,
        *,
        bearer_token: str,
        search: str,
        doc_in_archive: DocInArchive = "BASE",
        page: int = 0,
        size: int = 5,
    ) -> Any:
        """``GET api/full-search``."""
        params = full_search_params(
            search=search,
            doc_in_archive=doc_in_archive,
            page=page,
            size=size,
        )
        response = await self._transport.request(
            "GET",
            "/api/full-search",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def list_documents(
        self,
        *,
        bearer_token: str,
        search: str,
        page: int = 0,
        size: int = 5,
    ) -> Any:
        """``GET api/document`` fallback list (shortSummary only)."""
        params = document_list_fallback_params(search=search, page=page, size=size)
        response = await self._transport.request(
            "GET",
            "/api/document",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def list_documents_filtered(
        self,
        *,
        bearer_token: str,
        params: dict[str, Any],
    ) -> Any:
        """``GET api/document`` with curated DocumentFilter query params."""
        response = await self._transport.request(
            "GET",
            "/api/document",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def full_search_ext(
        self,
        *,
        bearer_token: str,
        params: dict[str, Any],
    ) -> Any:
        """``GET api/full-search/ext`` — OpenSearch + DocumentFilter query params."""
        response = await self._transport.request(
            "GET",
            "/api/full-search/ext",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def download_attachment(
        self,
        *,
        bearer_token: str,
        document_id: str,
        attachment_id: str,
    ) -> tuple[bytes, str]:
        """``GET api/document/{documentId}/attachment/{id}`` → (bytes, content_type)."""
        doc_id = document_id.strip()
        att_id = attachment_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents hits",
            )
        if not att_id or "*" in att_id or "?" in att_id:
            raise EdmsClientError(
                code="invalid_attachment_id",
                message="attachment_id must be an exact id (no wildcards)",
                hint="Take attachment_id from list_document_attachments",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}/attachment/{att_id}",
            bearer_token=bearer_token,
        )
        content_type = response.headers.get("content-type", "application/octet-stream")
        return response.content, content_type

    async def upload_attachment(
        self,
        *,
        bearer_token: str,
        document_id: str,
        filename: str,
        content: bytes,
        content_type: str = "application/octet-stream",
        additional: bool = False,
    ) -> dict[str, Any]:
        """``POST api/document/{id}/attachment`` (or ``additional-attachment``) multipart.

        SoT permission: ``DOCUMENT_UPDATE_ATTACHMENT`` / ``DOCUMENT_ADD_DOCUMENTS``
        (``CheckDocumentPermission`` on AttachmentDocumentController).
        """
        doc_id = _exact_document_id(document_id)
        name = filename.strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            raise EdmsClientError(
                code="invalid_attachment_filename",
                message="filename must be a plain basename",
                hint="Pass the original file name without path segments",
            )
        if not content:
            raise EdmsClientError(
                code="attachment_content_empty",
                message="attachment content is empty",
                hint="Decode a non-empty file before upload",
            )
        suffix = "/additional-attachment" if additional else "/attachment"
        media = content_type.strip() or "application/octet-stream"
        response = await self._transport.request(
            "POST",
            f"/api/document/{doc_id}{suffix}",
            bearer_token=bearer_token,
            files={"file": (name, content, media)},
        )
        assert_write_http_ok(response.status_code)
        raw = response.json()
        if not isinstance(raw, dict):
            raise EdmsClientError(
                code="sed_write_bad_body",
                message="SED attach returned a non-object body",
                hint="Inspect SED logs; do not invent attachment_id",
                status_code=response.status_code,
            )
        return raw

    async def list_attachments(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{documentId}/attachment``."""
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents hits",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}/attachment",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_document(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{id}``."""
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents hits",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_document_all(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{id}/all`` — card + permission (whitelist downstream)."""
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents hits",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}/all",
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_view_entries(
        self,
        *,
        bearer_token: str,
        view_id: str,
        params: dict[str, Any],
    ) -> Any:
        """``GET api/document/view/{id}/entry``."""
        vid = view_id.strip()
        if not vid or "*" in vid or "?" in vid:
            raise EdmsClientError(
                code="invalid_view_id",
                message="custom_view_id must be an exact id",
                hint="Resolve view id from SED custom-view list (not invented)",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/view/{vid}/entry",
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def document_facet(
        self,
        *,
        bearer_token: str,
        facet: str,
        params: dict[str, Any],
    ) -> Any:
        """``GET api/document/{year|status|recipient|status-group}``."""
        path_by_facet = {
            "year": "/api/document/year",
            "status": "/api/document/status",
            "recipient": "/api/document/recipient",
            "status_group": "/api/document/status-group",
        }
        path = path_by_facet.get(facet)
        if path is None:
            raise EdmsClientError(
                code="invalid_facet",
                message=f"Unknown facet={facet!r}",
                hint="Use year|status|recipient|status_group",
            )
        response = await self._transport.request(
            "GET",
            path,
            bearer_token=bearer_token,
            params=params,
        )
        return response.json()

    async def list_latest_documents(self, *, bearer_token: str) -> Any:
        """``GET api/latest-document``."""
        response = await self._transport.request(
            "GET",
            "/api/latest-document",
            bearer_token=bearer_token,
        )
        return response.json()

    async def my_work_stats(self, *, bearer_token: str, scope: str) -> Any:
        """``GET api/document/stat/user-{executor|control|author|smdo}``."""
        path_by_scope = {
            "executor": "/api/document/stat/user-executor",
            "control": "/api/document/stat/user-control",
            "author": "/api/document/stat/user-author",
            "smdo": "/api/document/stat/user-smdo",
        }
        path = path_by_scope.get(scope)
        if path is None:
            raise EdmsClientError(
                code="invalid_stats_scope",
                message=f"Unknown scope={scope!r}",
                hint="Use executor|control|author|smdo",
            )
        response = await self._transport.request(
            "GET",
            path,
            bearer_token=bearer_token,
        )
        return response.json()

    async def list_related_documents(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document-link/{documentId}``."""
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id",
                hint="Take document_id from search_documents / get_document",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document-link/{doc_id}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def get_process_activity(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{id}/bpmn`` — process activities (strip catalog in tool)."""
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id",
                hint="Take document_id from search_documents / get_document",
            )
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}/bpmn",
            bearer_token=bearer_token,
        )
        return response.json()

    async def queue_count(self, *, bearer_token: str, metric: str) -> Any:
        """``GET api/count/document|task/...`` home counters."""
        path_by_metric = {
            "introduction": "/api/count/document/introduction",
            "additional_agreement": "/api/count/document/additional-agreement",
            "control": "/api/count/document/control",
            "in_work": "/api/count/document/in-work",
            "task_on_execution": "/api/count/task/on-execution",
            "task_on_control": "/api/count/task/on-control",
            "task_overdue": "/api/count/task/overdue",
            "task_expires": "/api/count/task/expires",
            "task_date_request": "/api/count/task/date-request",
        }
        path = path_by_metric.get(metric)
        if path is None:
            raise EdmsClientError(
                code="invalid_queue_metric",
                message=f"Unknown metric={metric!r}",
                hint="Use introduction|additional_agreement|control|in_work|task_on_execution|…",
            )
        response = await self._transport.request("GET", path, bearer_token=bearer_token)
        return response.json()

    async def list_recipients(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{id}/recipient``."""
        return await self._get_document_collection(
            bearer_token=bearer_token,
            document_id=document_id,
            suffix="/recipient",
        )

    async def list_introductions(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{documentId}/introduction``."""
        return await self._get_document_collection(
            bearer_token=bearer_token,
            document_id=document_id,
            suffix="/introduction",
        )

    async def list_additional_documents(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document/{documentId}/additional-document``."""
        return await self._get_document_collection(
            bearer_token=bearer_token,
            document_id=document_id,
            suffix="/additional-document",
        )

    async def list_comments(self, *, bearer_token: str, document_id: str) -> Any:
        """``GET api/document-comment/{documentId}``."""
        doc_id = _exact_document_id(document_id)
        response = await self._transport.request(
            "GET",
            f"/api/document-comment/{doc_id}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def _get_document_collection(
        self,
        *,
        bearer_token: str,
        document_id: str,
        suffix: str,
    ) -> Any:
        doc_id = _exact_document_id(document_id)
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}{suffix}",
            bearer_token=bearer_token,
        )
        return response.json()

    async def archive_document(self, *, bearer_token: str, document_id: str) -> int:
        """``PUT api/document/{id}/archive`` with ``{inArchive: true}``.

        Returns HTTP status (SoT often returns empty 200 body).
        """
        doc_id = document_id.strip()
        if not doc_id or "*" in doc_id or "?" in doc_id:
            raise EdmsClientError(
                code="invalid_document_id",
                message="document_id must be an exact id (no wildcards)",
                hint="Take document_id from search_documents / get_document",
            )
        response = await self._transport.request(
            "PUT",
            f"/api/document/{doc_id}/archive",
            bearer_token=bearer_token,
            json_body={"inArchive": True},
        )
        assert_write_http_ok(response.status_code)
        return response.status_code

    async def get_document_process(self, *, bearer_token: str, document_id: str) -> dict[str, Any]:
        """``GET api/document/{documentId}/process`` → ``DocumentProcessDto``."""
        doc_id = _exact_document_id(document_id)
        response = await self._transport.request(
            "GET",
            f"/api/document/{doc_id}/process",
            bearer_token=bearer_token,
        )
        raw = response.json()
        if not isinstance(raw, dict):
            raise EdmsClientError(
                code="sed_process_bad_body",
                message="SED process endpoint returned a non-object body",
                hint="Inspect DocumentProcessDto; do not invent process_id",
                status_code=response.status_code,
            )
        return raw

    async def register_document(
        self,
        *,
        bearer_token: str,
        document_id: str,
        process_id: str,
        employee_id: str,
        ignore_errors: bool = False,
        reg_date: str = "",
        profile_id: str = "",
    ) -> int:
        """``POST api/document/{doc}/process/{processId}/registration`` (often 204).

        SoT body: ``RegistrationProcessRequest`` (``employeeId`` + ``ignoreErrors`` @NotNull).
        Permission: ``DOCUMENT_PROCESS_REGISTRATION`` (or FREE when ``profileId`` set).
        """
        doc_id = _exact_document_id(document_id)
        proc_id = process_id.strip()
        emp_id = employee_id.strip()
        for label, value in (("process_id", proc_id), ("employee_id", emp_id)):
            if not value or "*" in value or "?" in value:
                raise EdmsClientError(
                    code=f"invalid_{label}",
                    message=f"{label} must be an exact UUID",
                    hint="Resolve from get_document process / get_current_user; never invent",
                )
            try:
                uuid.UUID(value)
            except ValueError as exc:
                raise EdmsClientError(
                    code=f"invalid_{label}",
                    message=f"{label} must be a UUID",
                    hint="Take exact ids from SED hits",
                ) from exc

        body: dict[str, Any] = {
            "employeeId": emp_id,
            "ignoreErrors": ignore_errors,
        }
        reg = reg_date.strip()
        if reg:
            body["regDate"] = reg
        pid = profile_id.strip()
        if pid:
            try:
                uuid.UUID(pid)
            except ValueError as exc:
                raise EdmsClientError(
                    code="invalid_profile_id",
                    message="profile_id must be a UUID when provided",
                    hint="Optional free-registration profile; never invent",
                ) from exc
            body["profileId"] = pid

        response = await self._transport.request(
            "POST",
            f"/api/document/{doc_id}/process/{proc_id}/registration",
            bearer_token=bearer_token,
            json_body=body,
        )
        assert_write_http_ok(response.status_code)
        return response.status_code

    async def free_register_document(
        self,
        *,
        bearer_token: str,
        document_id: str,
        process_id: str,
        employee_id: str,
        reg_num: str = "",
        reg_date: str = "",
        journal_number: str = "",
        ignore_errors: bool = False,
        use_reserve_reg_num: bool = False,
    ) -> int:
        """``POST api/document/{doc}/process/{processId}/free-registration``.

        SoT body: ``FreeRegistrationProcessRequest``. When ``use_reserve_reg_num`` is
        false, SED requires non-blank ``regNum`` + ``regDate`` (never invent either).
        Permission: ``DOCUMENT_PROCESS_FREE_REGISTRATION``.
        """
        doc_id = _exact_document_id(document_id)
        hint = "Resolve from get_document process / get_current_user; never invent"
        proc_id = _exact_uuid_field(process_id, label="process_id", hint=hint)
        emp_id = _exact_uuid_field(employee_id, label="employee_id", hint=hint)

        body: dict[str, Any] = {
            "employeeId": emp_id,
            "ignoreErrors": ignore_errors,
            "useReserveRegNum": use_reserve_reg_num,
        }
        num = reg_num.strip()
        if num:
            body["regNum"] = num
        reg = reg_date.strip()
        if reg:
            body["regDate"] = reg
        journal = journal_number.strip()
        if journal:
            try:
                body["journalNumber"] = int(journal)
            except ValueError as exc:
                raise EdmsClientError(
                    code="invalid_journal_number",
                    message="journal_number must be an integer when provided",
                    hint="Pass SED registration journal number or leave empty",
                ) from exc

        if not use_reserve_reg_num:
            if not num:
                raise EdmsClientError(
                    code="reg_num_required",
                    message="reg_num is required unless use_reserve_reg_num=true",
                    hint="Pass the exact reg number; never invent one",
                )
            if not reg:
                raise EdmsClientError(
                    code="reg_date_required",
                    message="reg_date is required unless use_reserve_reg_num=true",
                    hint="Pass ISO-8601 Instant for SED regDate",
                )

        response = await self._transport.request(
            "POST",
            f"/api/document/{doc_id}/process/{proc_id}/free-registration",
            bearer_token=bearer_token,
            json_body=body,
        )
        assert_write_http_ok(response.status_code)
        return response.status_code

    async def bpmn_start_before(
        self,
        *,
        bearer_token: str,
        document_id: str,
        process_id: str,
        activity_id: str,
        employee_ids: list[str] | None = None,
    ) -> int:
        """``PUT …/bpmn/start-before`` — ``BpmnStartBeforeRequest``; ``DOCUMENT_PROCESS_MOVE``."""
        return await self._bpmn_start_move(
            bearer_token=bearer_token,
            document_id=document_id,
            process_id=process_id,
            activity_id=activity_id,
            employee_ids=employee_ids,
            path_suffix="start-before",
        )

    async def bpmn_start_after(
        self,
        *,
        bearer_token: str,
        document_id: str,
        process_id: str,
        activity_id: str,
        employee_ids: list[str] | None = None,
    ) -> int:
        """``PUT …/bpmn/start-after`` — same body as start-before; ``DOCUMENT_PROCESS_MOVE``."""
        return await self._bpmn_start_move(
            bearer_token=bearer_token,
            document_id=document_id,
            process_id=process_id,
            activity_id=activity_id,
            employee_ids=employee_ids,
            path_suffix="start-after",
        )

    async def _bpmn_start_move(
        self,
        *,
        bearer_token: str,
        document_id: str,
        process_id: str,
        activity_id: str,
        employee_ids: list[str] | None,
        path_suffix: str,
    ) -> int:
        """Shared PUT for Camunda start-before / start-after."""
        doc_id = _exact_document_id(document_id)
        proc_id = _exact_uuid_field(
            process_id,
            label="process_id",
            hint="Resolve from GET api/document/{id}/process; never invent",
        )
        act_id = activity_id.strip()
        if not act_id or "*" in act_id or "?" in act_id:
            raise EdmsClientError(
                code="invalid_activity_id",
                message="activity_id must be an exact BPMN activity key",
                hint="Take activity_id from get_document_process_summary; never invent",
            )

        body: dict[str, Any] = {"id": act_id}
        emp_hint = "Pass exact employee UUIDs from search_employees / get_current_user"
        cleaned = [_exact_uuid_field(raw, label="employee_id", hint=emp_hint) for raw in (employee_ids or []) if raw.strip()]
        if cleaned:
            body["employees"] = cleaned

        response = await self._transport.request(
            "PUT",
            f"/api/document/{doc_id}/process/{proc_id}/bpmn/{path_suffix}",
            bearer_token=bearer_token,
            json_body=body,
        )
        assert_write_http_ok(response.status_code)
        return response.status_code

    async def create_document(
        self,
        *,
        bearer_token: str,
        profile_id: str,
        short_summary: str = "",
        correspondent_id: str = "",
        correspondent_name: str = "",
        delivery_method_id: str = "",
    ) -> dict[str, Any]:
        """``POST api/document`` — CREATE_DOCUMENT; adapter always sends ``draft=true``.

        SoT body: ``DocumentCreateAction`` (only ``profileId`` @NotNull). Response:
        ``DocumentWithPermissions.document.id``.
        """
        pid = profile_id.strip()
        if not pid or "*" in pid or "?" in pid:
            raise EdmsClientError(
                code="invalid_profile_id",
                message="profile_id must be an exact UUID from search_directory(doc_profile)",
                hint="Resolve doc_profile with doc_category_const; never invent profile_id",
            )
        try:
            uuid.UUID(pid)
        except ValueError as exc:
            raise EdmsClientError(
                code="invalid_profile_id",
                message="profile_id must be a UUID",
                hint="Take profile_id from search_directory hits for doc_profile",
            ) from exc

        body: dict[str, Any] = {"profileId": pid, "draft": True}
        summary = short_summary.strip()
        if summary:
            body["shortSummary"] = summary
        corr_id = correspondent_id.strip()
        if corr_id:
            try:
                uuid.UUID(corr_id)
            except ValueError as exc:
                raise EdmsClientError(
                    code="invalid_correspondent_id",
                    message="correspondent_id must be a UUID when provided",
                    hint="Create/resolve correspondent first; never invent id",
                ) from exc
            body["correspondentId"] = corr_id
        corr_name = correspondent_name.strip()
        if corr_name:
            body["correspondentName"] = corr_name
        delivery = delivery_method_id.strip()
        if delivery:
            try:
                body["deliveryMethodId"] = int(delivery)
            except ValueError as exc:
                raise EdmsClientError(
                    code="invalid_delivery_method_id",
                    message="delivery_method_id must be an integer SED id",
                    hint="Take id from search_directory(delivery_method)",
                ) from exc

        response = await self._transport.request(
            "POST",
            "/api/document",
            bearer_token=bearer_token,
            json_body=body,
        )
        assert_write_http_ok(response.status_code)
        raw = response.json()
        if not isinstance(raw, dict):
            raise EdmsClientError(
                code="sed_write_bad_body",
                message="SED create document returned a non-object body",
                hint="Inspect SED logs; do not invent document_id",
                status_code=response.status_code,
            )
        return raw
