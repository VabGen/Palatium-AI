# src/palatium_ai/domain/mcp/external_schemas.py

"""Frozen pydantic I/O for external MCP stubs — platform pin source of truth (070).

Stubs (mcp_servers/*) import these modules directly — do not mirror in contract.py.
"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Limits shared with stub truncation (single source — do not duplicate in mcp_servers).
EDMS_QUERY_MAX_CHARS = 200
EDMS_DOCUMENT_ID_MAX_CHARS = 128
EDMS_EMPLOYEE_QUERY_MAX_CHARS = 120
ANALYTICS_PERIOD_MAX_CHARS = 64

EDMS_PAGE_MAX_CHARS = 8
EDMS_SIZE_MAX_CHARS = 8
EDMS_FILTER_ID_MAX_CHARS = 128
EDMS_FILTER_NAME_MAX_CHARS = 120
EDMS_FILTER_LIST_MAX_CHARS = 400
EDMS_FILTER_DATE_MAX_CHARS = 32
EDMS_FILTER_BOOL_MAX_CHARS = 8
EDMS_FILTER_JSON_MAX_CHARS = 8000
EDMS_ATTACHMENT_ID_MAX_CHARS = 128
EDMS_BPMN_ACTIVITY_ID_MAX_CHARS = 128
# MCP attach slice: hard caps (not SED limits). Encoded ≈ 4/3 decoded + padding.
EDMS_ATTACHMENT_DECODED_MAX_BYTES = 5 * 1024 * 1024
EDMS_ATTACHMENT_CONTENT_BASE64_MAX_CHARS = (EDMS_ATTACHMENT_DECODED_MAX_BYTES * 4) // 3 + 8
EDMS_TASK_TEXT_MAX_CHARS = 200

EdmsDocInArchive = Literal["BASE", "ARCHIVE", "ALL"]


def _nonempty(value: str) -> bool:
    return bool(value.strip())


class EdmsSearchDocumentsInput(BaseModel):
    """Input for ``mcp:edms.search_documents``.

    Free-text ``query`` and/or curated DocumentFilter fields (string-encoded for
    pin fingerprint stability). At least one criterion besides page/size/archive
    slice is required.
    """

    model_config = ConfigDict(frozen=True)

    query: str = Field(
        default="",
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Free-text search (full-search when no structured filters). Empty if only filters.",
    )
    doc_in_archive: EdmsDocInArchive = Field(
        default="BASE",
        description="Archive slice: BASE | ARCHIVE | ALL (Канцлер docInArchive).",
    )
    page: str = Field(
        default="0",
        max_length=EDMS_PAGE_MAX_CHARS,
        description="Zero-based page index (string-encoded).",
    )
    size: str = Field(
        default="",
        max_length=EDMS_SIZE_MAX_CHARS,
        description="Page size 1-50 (string-encoded). Empty = adapter default max_hits.",
    )
    category_constants: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Comma-separated DocCategory: INTERN,INCOMING,OUTGOING,MEETING,…",
    )
    reg_number: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Registration number fragment (DocumentFilter.regNumber).",
    )
    out_reg_number: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Outgoing registration number fragment.",
    )
    short_summary: str = Field(
        default="",
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Short summary / title fragment (structured path).",
    )
    document_type_ids: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Comma-separated document type ids from search_directory document_type.",
    )
    author_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Author employee UUID.",
    )
    author_last_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Author last name fragment.",
    )
    author_first_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Author first name fragment.",
    )
    author_middle_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Author middle name fragment.",
    )
    correspondent_ids: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Comma-separated correspondent UUIDs.",
    )
    correspondent_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Correspondent name fragment.",
    )
    recipient_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Recipient name fragment.",
    )
    status: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Comma-separated DocumentStatus values from SED enum.",
    )
    date_reg_start: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="Registration date from (ISO date/datetime).",
    )
    date_reg_end: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="Registration date to (ISO date/datetime).",
    )
    journal_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Registration journal UUID.",
    )
    create_date_start: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="Create date from (ISO).",
    )
    create_date_end: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="Create date to (ISO).",
    )
    author_current_user: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — documents authored by current user.",
    )
    task_executor_current_user: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — current user is task executor.",
    )
    signing_current_user: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — current user on signing.",
    )
    agreement_current_user: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — current user on agreement.",
    )
    filter_json: str = Field(
        default="",
        max_length=EDMS_FILTER_JSON_MAX_CHARS,
        description=(
            "Full DocumentFilter as JSON object (camelCase keys). "
            "Merged with first-class fields; first-class wins on clash. "
            "With non-empty query → GET api/full-search/ext."
        ),
    )
    saved_filter_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Saved search template id (GET api/filter/id/{id}); merges field map into DocumentFilter.",
    )
    custom_view_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Custom view id → GET api/document/view/{id}/entry (list under view filter).",
    )
    includes: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description=(
            "Comma-separated HTTP DocumentFilter.Include tokens for list expansion "
            "(DOCUMENT_TYPE,CORRESPONDENT,RECIPIENT,CURRENCY,…). "
            "Forces GET api/document path; not a search criterion alone. "
            "For full nested card prefer get_document(document_id) after hits."
        ),
    )

    @model_validator(mode="after")
    def _require_search_criterion(self) -> Self:
        if (
            _nonempty(self.query)
            or _nonempty(self.filter_json)
            or _nonempty(self.saved_filter_id)
            or _nonempty(self.custom_view_id)
        ):
            return self
        structured = (
            self.category_constants,
            self.reg_number,
            self.out_reg_number,
            self.short_summary,
            self.document_type_ids,
            self.author_id,
            self.author_last_name,
            self.author_first_name,
            self.author_middle_name,
            self.correspondent_ids,
            self.correspondent_name,
            self.recipient_name,
            self.status,
            self.date_reg_start,
            self.date_reg_end,
            self.journal_id,
            self.create_date_start,
            self.create_date_end,
            self.author_current_user,
            self.task_executor_current_user,
            self.signing_current_user,
            self.agreement_current_user,
        )
        if any(_nonempty(item) for item in structured):
            return self
        raise ValueError(
            "Provide query, filter_json, or at least one structured document filter "
            "(reg_number, category_constants, author_*, correspondent_*, status, dates, …)"
        )


EDMS_IDEMPOTENCY_KEY_MAX_CHARS = 128


class EdmsArchiveDocumentInput(BaseModel):
    """Input for ``mcp:edms.archive_document`` (EDMS write; not canonical ``ingest_document``)."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="EDMS document identifier to archive.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key; empty → key from document_id.",
    )


class EdmsRegisterDocumentInput(BaseModel):
    """Input for ``mcp:edms.register_document`` (process registration; Host HITL).

    SoT: ``POST api/document/{doc}/process/{processId}/registration``
    (``RegistrationProcessRequest``; ``DOCUMENT_PROCESS_REGISTRATION``).
    Empty ``employee_id`` / ``process_id`` → resolve via ``employee/me`` / ``GET …/process``.
    """

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact SED document UUID (from create_document / get_document).",
    )
    employee_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Registrar employee UUID; empty → GET api/employee/me (never invent).",
    )
    process_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Document process UUID; empty → GET api/document/{id}/process.id.",
    )
    ignore_errors: str = Field(
        default="false",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="SED ignoreErrors flag (default false / fail-closed).",
    )
    reg_date: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="Optional ISO-8601 Instant for regDate.",
    )
    profile_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Optional alternate profile (switches to FREE_REGISTRATION permission).",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsFreeRegisterDocumentInput(BaseModel):
    """Input for ``mcp:edms.free_register_document`` (arbitrary reg number; Host HITL).

    SoT: ``POST api/document/{doc}/process/{processId}/free-registration``
    (``FreeRegistrationProcessRequest``; ``DOCUMENT_PROCESS_FREE_REGISTRATION``).
    When ``use_reserve_reg_num`` is false, SED requires ``reg_num`` + ``reg_date``.
    """

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact SED document UUID (from create_document / get_document).",
    )
    reg_num: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Exact registration number; required unless use_reserve_reg_num=true.",
    )
    reg_date: str = Field(
        default="",
        max_length=EDMS_FILTER_DATE_MAX_CHARS,
        description="ISO-8601 Instant; required unless use_reserve_reg_num=true.",
    )
    employee_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Registrar employee UUID; empty → GET api/employee/me.",
    )
    process_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Document process UUID; empty → GET api/document/{id}/process.id.",
    )
    journal_number: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Optional SED registration journal number (integer as string).",
    )
    ignore_errors: str = Field(
        default="false",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="SED ignoreErrors flag (default false).",
    )
    use_reserve_reg_num: str = Field(
        default="false",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="If true → use previously reserved reg number on the card.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsBpmnStartBeforeInput(BaseModel):
    """Input for ``mcp:edms.bpmn_start_before`` (process move; Host HITL).

    SoT: ``PUT api/document/{doc}/process/{processId}/bpmn/start-before``
    (``BpmnStartBeforeRequest``; ``DOCUMENT_PROCESS_MOVE``).
    ``activity_id`` is the BPMN definition key from ``get_document_process_summary``.
    """

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact SED document UUID (from create_document / get_document).",
    )
    activity_id: str = Field(
        min_length=1,
        max_length=EDMS_BPMN_ACTIVITY_ID_MAX_CHARS,
        description="Exact BPMN activity key (from get_document_process_summary); never invent.",
    )
    process_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Document process UUID; empty → GET api/document/{id}/process.id.",
    )
    employee_ids: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Optional comma-separated employee UUIDs for NEXT_STEP_EMPLOYEES.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsBpmnStartAfterInput(BaseModel):
    """Input for ``mcp:edms.bpmn_start_after`` (process move; Host HITL).

    SoT: ``PUT api/document/{doc}/process/{processId}/bpmn/start-after``
    (same ``BpmnStartBeforeRequest`` body; ``DOCUMENT_PROCESS_MOVE``).
    """

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact SED document UUID (from create_document / get_document).",
    )
    activity_id: str = Field(
        min_length=1,
        max_length=EDMS_BPMN_ACTIVITY_ID_MAX_CHARS,
        description="Exact BPMN activity key (from get_document_process_summary); never invent.",
    )
    process_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Document process UUID; empty → GET api/document/{id}/process.id.",
    )
    employee_ids: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Optional comma-separated employee UUIDs for NEXT_STEP_EMPLOYEES.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsAttachDocumentFileInput(BaseModel):
    """Input for ``mcp:edms.attach_document_file`` (multipart upload; Host HITL).

    SoT: ``POST api/document/{id}/attachment`` (``DOCUMENT_UPDATE_ATTACHMENT``).
    Bytes travel as base64 in this MCP slice (size-capped); Host blob_ref is later.
    """

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact SED document UUID (from create_document / get_document).",
    )
    filename: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Plain basename for the uploaded file (no path segments).",
    )
    content_base64: str = Field(
        min_length=1,
        max_length=EDMS_ATTACHMENT_CONTENT_BASE64_MAX_CHARS,
        description="File bytes as standard base64 (decoded ≤ 5 MiB in this slice).",
    )
    content_type: str = Field(
        default="application/octet-stream",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="MIME type for the multipart part.",
    )
    additional: str = Field(
        default="",
        max_length=16,
        description="If true/1/yes → POST additional-attachment; else main attachment.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsCreateDocumentInput(BaseModel):
    """Input for ``mcp:edms.create_document`` (draft РКК; Host HITL).

    Adapter always sends SED ``draft=true``. ``profile_id`` is the only SoT
    ``@NotNull`` field on ``DocumentCreateAction``.
    """

    model_config = ConfigDict(frozen=True)

    profile_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Document profile UUID from search_directory(doc_profile); never invent.",
    )
    short_summary: str = Field(
        default="",
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Optional short summary / content for the draft card.",
    )
    correspondent_id: str = Field(
        default="",
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Optional correspondent UUID after search_directory / create_correspondent.",
    )
    correspondent_name: str = Field(
        default="",
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Optional correspondent display name (SED free-text field).",
    )
    delivery_method_id: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Optional delivery method integer id from search_directory(delivery_method).",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key.",
    )


class EdmsCreateCorrespondentInput(BaseModel):
    """Input for ``mcp:edms.create_correspondent`` (write; Host HITL)."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(
        min_length=1,
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Correspondent/organization display name (from letter/file after FTS miss).",
    )
    code: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Required SED code (Post validation); short unique code for HITL review.",
    )
    address: str = Field(
        default="",
        max_length=EDMS_QUERY_MAX_CHARS,
        description="Optional postal address.",
    )
    mail: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Optional email.",
    )
    phone: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Optional phone.",
    )
    idempotency_key: str = Field(
        default="",
        max_length=EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
        description="Optional HITL/card idempotency key; empty → key from name+code+actor.",
    )


class EdmsGetCurrentUserInput(BaseModel):
    """Input for ``mcp:edms.get_current_user`` (no parameters)."""

    model_config = ConfigDict(frozen=True)


class EdmsGetDocumentInput(BaseModel):
    """Input for ``mcp:edms.get_document``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact EDMS document UUID / id (no wildcards).",
    )
    include_dates: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — include create_date and reg_date when present.",
    )
    include_permissions: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description=(
            "true|false — fetch GET …/all and return allowed DocOperationType names only "
            "(never full permission dump / process history)."
        ),
    )


class EdmsGetEmployeeInput(BaseModel):
    """Input for ``mcp:edms.get_employee``."""

    model_config = ConfigDict(frozen=True)

    employee_id: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Exact SED employee UUID from search_employees hits.",
    )
    include_roles: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — also GET api/employee/{id}/role (id+name only).",
    )
    include_groups: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — also GET api/employee/{id}/group (id+name only).",
    )


class EdmsGetTaskInput(BaseModel):
    """Input for ``mcp:edms.get_task`` (document-scoped TaskDocumentController)."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Parent document UUID (required — global task get-by-id does not exist).",
    )
    task_id: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Task UUID from search_tasks hits.",
    )
    include_permissions: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — GET …/task/{id}/all and return allowed ops only.",
    )


class EdmsSearchEmployeesInput(BaseModel):
    """Input for ``mcp:edms.search_employees``.

    ``query`` shortcut and/or explicit EmployeeFilter fields. At least one
    name/dept/post criterion required.
    """

    model_config = ConfigDict(frozen=True)

    query: str = Field(
        default="",
        max_length=EDMS_EMPLOYEE_QUERY_MAX_CHARS,
        description="Name fragment → lastName + fullPostName when FIO fields empty.",
    )
    first_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Employee first name (overrides query for firstName).",
    )
    last_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Employee last name (overrides query for lastName).",
    )
    middle_name: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Employee middle name.",
    )
    department_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Department UUID filter.",
    )
    post_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Post UUID filter.",
    )
    fired: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false. Empty = false (active staff default).",
    )
    active: str = Field(
        default="",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false. Empty = true (active staff default).",
    )
    page: str = Field(
        default="0",
        max_length=EDMS_PAGE_MAX_CHARS,
        description="Zero-based page index (string-encoded).",
    )
    size: str = Field(
        default="",
        max_length=EDMS_SIZE_MAX_CHARS,
        description="Page size 1-50 (string-encoded). Empty = adapter default.",
    )
    match_mode: str = Field(
        default="",
        max_length=8,
        description=(
            "list (default/empty): POST api/employee/search. "
            "fts: top-1 GET api/employee/fts-lastname?fts= (query or last_name); "
            "404 → empty hits. Do not combine fts with dept/post/first/middle filters."
        ),
    )

    @model_validator(mode="after")
    def _require_employee_criterion(self) -> Self:
        if any(
            _nonempty(item)
            for item in (
                self.query,
                self.first_name,
                self.last_name,
                self.middle_name,
                self.department_id,
                self.post_id,
            )
        ):
            return self
        raise ValueError("Provide query or at least one of first_name/last_name/middle_name/department_id/post_id")


class EdmsListDocumentAttachmentsInput(BaseModel):
    """Input for ``mcp:edms.list_document_attachments``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact EDMS document UUID whose attachments to list.",
    )


class EdmsDownloadDocumentAttachmentInput(BaseModel):
    """Input for ``mcp:edms.download_document_attachment``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact EDMS document UUID.",
    )
    attachment_id: str = Field(
        min_length=1,
        max_length=EDMS_ATTACHMENT_ID_MAX_CHARS,
        description="Exact attachment UUID from list_document_attachments.",
    )
    extract_text: str = Field(
        default="true",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — extract text/OCR from downloaded bytes (default true).",
    )
    force_ocr: str = Field(
        default="false",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — prefer OCR path for images/scanned PDF when available.",
    )
    include_base64: str = Field(
        default="false",
        max_length=EDMS_FILTER_BOOL_MAX_CHARS,
        description="true|false — include capped base64 of file bytes (default false).",
    )
    max_chars: str = Field(
        default="",
        max_length=EDMS_SIZE_MAX_CHARS,
        description="Max extracted text chars (string-encoded). Empty = 32000.",
    )


class EdmsSearchTasksInput(BaseModel):
    """Input for ``mcp:edms.search_tasks`` (HTTP TaskFilter)."""

    model_config = ConfigDict(frozen=True)

    task_text: str = Field(
        default="",
        max_length=EDMS_TASK_TEXT_MAX_CHARS,
        description="Task text fragment (TaskFilter.taskText).",
    )
    document_reg_num: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="Document registration number fragment.",
    )
    task_status: str = Field(
        default="",
        max_length=EDMS_FILTER_NAME_MAX_CHARS,
        description="ON_EXECUTION | EXECUTED (empty = any).",
    )
    executor_first_name: str = Field(default="", max_length=EDMS_FILTER_NAME_MAX_CHARS)
    executor_last_name: str = Field(default="", max_length=EDMS_FILTER_NAME_MAX_CHARS)
    executor_middle_name: str = Field(default="", max_length=EDMS_FILTER_NAME_MAX_CHARS)
    current_user_author: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    current_user_on_control: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    current_user_on_execution: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    current_user_expires_task: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    current_user_overdue: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    current_user_endless: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    fetch_executors: str = Field(default="", max_length=EDMS_FILTER_BOOL_MAX_CHARS)
    includes: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Comma-separated: DOCUMENT,DOCUMENT_CORRESPONDENT.",
    )
    page: str = Field(default="0", max_length=EDMS_PAGE_MAX_CHARS)
    size: str = Field(default="", max_length=EDMS_SIZE_MAX_CHARS)

    @model_validator(mode="after")
    def _require_task_criterion(self) -> Self:
        if any(
            _nonempty(item)
            for item in (
                self.task_text,
                self.document_reg_num,
                self.task_status,
                self.executor_first_name,
                self.executor_last_name,
                self.executor_middle_name,
                self.current_user_author,
                self.current_user_on_control,
                self.current_user_on_execution,
                self.current_user_expires_task,
                self.current_user_overdue,
                self.current_user_endless,
            )
        ):
            return self
        raise ValueError(
            "Provide at least one TaskFilter criterion (task_text, document_reg_num, task_status, executor_*, current_user_*)"
        )


EDMS_DIRECTORY_ID_MAX_CHARS = 64
EDMS_DIRECTORY_CATEGORY_MAX_CHARS = 32
EDMS_DIRECTORY_SEARCH_MAX_CHARS = 120
EDMS_DIRECTORY_PAGE_MAX_CHARS = 8
EDMS_DIRECTORY_SIZE_MAX_CHARS = 8
EDMS_DOC_CATEGORY_CONST_MAX_CHARS = 32

EdmsDirectoryCategory = Literal[
    "informational",
    "org",
    "appeals",
    "contracts",
    "aismv",
    "archive",
    "setup",
]


class EdmsListDirectoriesInput(BaseModel):
    """Input for ``mcp:edms.list_directories``."""

    model_config = ConfigDict(frozen=True)

    category: str = Field(
        default="",
        max_length=EDMS_DIRECTORY_CATEGORY_MAX_CHARS,
        description=(
            "Optional category filter: informational|org|appeals|contracts|aismv|archive|setup. Empty = all categories."
        ),
    )


class EdmsSearchDirectoryInput(BaseModel):
    """Input for ``mcp:edms.search_directory``."""

    model_config = ConfigDict(frozen=True)

    directory_id: str = Field(
        min_length=1,
        max_length=EDMS_DIRECTORY_ID_MAX_CHARS,
        description="Directory catalog id from list_directories (e.g. document_type, correspondent).",
    )
    search: str = Field(
        default="",
        max_length=EDMS_DIRECTORY_SEARCH_MAX_CHARS,
        description="Optional name fragment for SED BasicSearch/filter search param.",
    )
    page: str = Field(
        default="0",
        max_length=EDMS_DIRECTORY_PAGE_MAX_CHARS,
        description="Zero-based page index (string-encoded).",
    )
    size: str = Field(
        default="20",
        max_length=EDMS_DIRECTORY_SIZE_MAX_CHARS,
        description="Page size 1-50 (string-encoded).",
    )
    doc_category_const: str = Field(
        default="",
        max_length=EDMS_DOC_CATEGORY_CONST_MAX_CHARS,
        description=(
            "Required for directory_id=doc_profile: INTERN|INCOMING|OUTGOING|MEETING|"
            "QUESTION|MEETING_QUESTION|APPEAL|CONTRACT|CUSTOM. Empty otherwise."
        ),
    )
    parent_id: str = Field(
        default="",
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description=(
            "Exact parent id for hierarchy drill-down: subject_parents → "
            "GET api/subject/parent/{id}; departments_roots → "
            "GET api/department/child-departments/{id}. Empty = roots/list."
        ),
    )
    match_mode: str = Field(
        default="",
        max_length=8,
        description=(
            "list (default/empty): paginated BasicSearch on catalog path. "
            "fts: top-1 GET {detail_base}/fts-name?fts=search when "
            "list_directories.supports_fts_name=true; 404 → empty hits (no invented id)."
        ),
    )


class EdmsGetDirectoryItemInput(BaseModel):
    """Input for ``mcp:edms.get_directory_item``."""

    model_config = ConfigDict(frozen=True)

    directory_id: str = Field(
        min_length=1,
        max_length=EDMS_DIRECTORY_ID_MAX_CHARS,
        description="Catalog id from list_directories (not employees* — use get_employee).",
    )
    item_id: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Entry id from search_directory hits.",
    )
    includes: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Optional Department Include tokens when directory_id=departments_roots.",
    )


class EdmsListDocumentFacetsInput(BaseModel):
    """Input for ``mcp:edms.list_document_facets``."""

    model_config = ConfigDict(frozen=True)

    facet: str = Field(
        min_length=1,
        max_length=32,
        description="year | status | recipient | status_group",
    )
    category_constants: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Optional comma-separated DocCategory filter.",
    )
    exclude_statuses: str = Field(
        default="",
        max_length=EDMS_FILTER_LIST_MAX_CHARS,
        description="Optional comma-separated DocumentStatus to exclude (status facet).",
    )
    filter_json: str = Field(
        default="",
        max_length=EDMS_FILTER_JSON_MAX_CHARS,
        description="Optional extra DocumentFilter JSON (camelCase).",
    )


class EdmsListRecentDocumentsInput(BaseModel):
    """Input for ``mcp:edms.list_recent_documents``."""

    model_config = ConfigDict(frozen=True)

    size: str = Field(
        default="10",
        max_length=EDMS_SIZE_MAX_CHARS,
        description="Max items 1-20 (string-encoded).",
    )


class EdmsListSavedSearchFiltersInput(BaseModel):
    """Input for ``mcp:edms.list_saved_search_filters``."""

    model_config = ConfigDict(frozen=True)

    scope: str = Field(
        default="employee",
        max_length=16,
        description="employee (mine) | all. Default employee.",
    )


class EdmsGetMyWorkStatsInput(BaseModel):
    """Input for ``mcp:edms.get_my_work_stats``."""

    model_config = ConfigDict(frozen=True)

    scope: str = Field(
        default="executor",
        max_length=16,
        description="executor | control | author | smdo (document only; task has no smdo).",
    )
    entity: str = Field(
        default="document",
        max_length=16,
        description="document | task — which stat/user-* family to call.",
    )


class EdmsListDocumentTasksInput(BaseModel):
    """Input for ``mcp:edms.list_document_tasks``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — lists tasks under api/document/{id}/task.",
    )


class EdmsListRelatedDocumentsInput(BaseModel):
    """Input for ``mcp:edms.list_related_documents``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — GET api/document-link/{documentId}.",
    )


class EdmsGetSavedSearchFilterInput(BaseModel):
    """Input for ``mcp:edms.get_saved_search_filter``."""

    model_config = ConfigDict(frozen=True)

    saved_filter_id: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Exact saved filter UUID from list_saved_search_filters.",
    )


class EdmsGetDocumentProcessSummaryInput(BaseModel):
    """Input for ``mcp:edms.get_document_process_summary``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — whitelisted GET api/document/{id}/bpmn.",
    )


class EdmsGetMyQueueCountsInput(BaseModel):
    """Input for ``mcp:edms.get_my_queue_counts``."""

    model_config = ConfigDict(frozen=True)

    metric: str = Field(
        default="in_work",
        max_length=32,
        description=(
            "introduction|additional_agreement|control|in_work|"
            "task_on_execution|task_on_control|task_overdue|task_expires|task_date_request"
        ),
    )


class EdmsListCustomViewsInput(BaseModel):
    """Input for ``mcp:edms.list_custom_views`` (no args)."""

    model_config = ConfigDict(frozen=True)


class EdmsListDepartmentEmployeesInput(BaseModel):
    """Input for ``mcp:edms.list_department_employees``."""

    model_config = ConfigDict(frozen=True)

    department_id: str = Field(
        min_length=1,
        max_length=EDMS_FILTER_ID_MAX_CHARS,
        description="Exact department UUID from search_directory(departments_roots).",
    )


class EdmsListDocumentRecipientsInput(BaseModel):
    """Input for ``mcp:edms.list_document_recipients``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — GET api/document/{id}/recipient.",
    )


class EdmsListDocumentIntroductionsInput(BaseModel):
    """Input for ``mcp:edms.list_document_introductions``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — GET api/document/{id}/introduction.",
    )


class EdmsListDocumentAdditionalDocumentsInput(BaseModel):
    """Input for ``mcp:edms.list_document_additional_documents``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — GET api/document/{id}/additional-document.",
    )


class EdmsListDocumentCommentsInput(BaseModel):
    """Input for ``mcp:edms.list_document_comments``."""

    model_config = ConfigDict(frozen=True)

    document_id: str = Field(
        min_length=1,
        max_length=EDMS_DOCUMENT_ID_MAX_CHARS,
        description="Exact document UUID — GET api/document-comment/{documentId}.",
    )


class AnalyticsSalesMetricsInput(BaseModel):
    """Input for ``mcp:analytics.get_sales_metrics``."""

    model_config = ConfigDict(frozen=True)

    period: str = Field(
        min_length=1,
        max_length=ANALYTICS_PERIOD_MAX_CHARS,
        description="Reporting period (e.g. 2025-Q1).",
    )


def pinned_input_schema(model: type[BaseModel]) -> dict[str, object]:
    """Build stable JSON Schema 2020-12 dict for platform fingerprinting."""
    raw = model.model_json_schema()
    properties: dict[str, object] = {}
    for name, spec in raw.get("properties", {}).items():
        if not isinstance(spec, dict):
            continue
        entry: dict[str, object] = {"type": "string"}
        if "description" in spec:
            entry["description"] = spec["description"]
        if "minLength" in spec:
            entry["minLength"] = spec["minLength"]
        if "maxLength" in spec:
            entry["maxLength"] = spec["maxLength"]
        if "enum" in spec:
            entry["enum"] = spec["enum"]
        if "default" in spec:
            entry["default"] = spec["default"]
        # $ref / anyOf for Literal — flatten enum from $defs when present
        if "$ref" in spec and isinstance(raw.get("$defs"), dict):
            ref = str(spec["$ref"]).rsplit("/", 1)[-1]
            defn = raw["$defs"].get(ref)
            if isinstance(defn, dict) and "enum" in defn:
                entry["enum"] = defn["enum"]
        properties[name] = entry
    # Align with FastMCP tool parameters (no $schema) for stable fingerprints.
    return {
        "type": "object",
        "properties": properties,
        "required": list(raw.get("required", [])),
        "additionalProperties": False,
    }


EDMS_SEARCH_DOCUMENTS_SCHEMA = pinned_input_schema(EdmsSearchDocumentsInput)
EDMS_ARCHIVE_DOCUMENT_SCHEMA = pinned_input_schema(EdmsArchiveDocumentInput)
EDMS_ATTACH_DOCUMENT_FILE_SCHEMA = pinned_input_schema(EdmsAttachDocumentFileInput)
EDMS_CREATE_CORRESPONDENT_SCHEMA = pinned_input_schema(EdmsCreateCorrespondentInput)
EDMS_CREATE_DOCUMENT_SCHEMA = pinned_input_schema(EdmsCreateDocumentInput)
EDMS_REGISTER_DOCUMENT_SCHEMA = pinned_input_schema(EdmsRegisterDocumentInput)
EDMS_FREE_REGISTER_DOCUMENT_SCHEMA = pinned_input_schema(EdmsFreeRegisterDocumentInput)
EDMS_BPMN_START_BEFORE_SCHEMA = pinned_input_schema(EdmsBpmnStartBeforeInput)
EDMS_BPMN_START_AFTER_SCHEMA = pinned_input_schema(EdmsBpmnStartAfterInput)
EDMS_GET_CURRENT_USER_SCHEMA = pinned_input_schema(EdmsGetCurrentUserInput)
EDMS_GET_DOCUMENT_SCHEMA = pinned_input_schema(EdmsGetDocumentInput)
EDMS_GET_EMPLOYEE_SCHEMA = pinned_input_schema(EdmsGetEmployeeInput)
EDMS_GET_TASK_SCHEMA = pinned_input_schema(EdmsGetTaskInput)
EDMS_GET_DIRECTORY_ITEM_SCHEMA = pinned_input_schema(EdmsGetDirectoryItemInput)
EDMS_SEARCH_EMPLOYEES_SCHEMA = pinned_input_schema(EdmsSearchEmployeesInput)
EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA = pinned_input_schema(EdmsListDocumentAttachmentsInput)
EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA = pinned_input_schema(EdmsDownloadDocumentAttachmentInput)
EDMS_SEARCH_TASKS_SCHEMA = pinned_input_schema(EdmsSearchTasksInput)
EDMS_LIST_DOCUMENT_FACETS_SCHEMA = pinned_input_schema(EdmsListDocumentFacetsInput)
EDMS_LIST_RECENT_DOCUMENTS_SCHEMA = pinned_input_schema(EdmsListRecentDocumentsInput)
EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA = pinned_input_schema(EdmsListSavedSearchFiltersInput)
EDMS_GET_MY_WORK_STATS_SCHEMA = pinned_input_schema(EdmsGetMyWorkStatsInput)
EDMS_LIST_DOCUMENT_TASKS_SCHEMA = pinned_input_schema(EdmsListDocumentTasksInput)
EDMS_LIST_RELATED_DOCUMENTS_SCHEMA = pinned_input_schema(EdmsListRelatedDocumentsInput)
EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA = pinned_input_schema(EdmsGetSavedSearchFilterInput)
EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA = pinned_input_schema(EdmsGetDocumentProcessSummaryInput)
EDMS_GET_MY_QUEUE_COUNTS_SCHEMA = pinned_input_schema(EdmsGetMyQueueCountsInput)
EDMS_LIST_CUSTOM_VIEWS_SCHEMA = pinned_input_schema(EdmsListCustomViewsInput)
EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA = pinned_input_schema(EdmsListDepartmentEmployeesInput)
EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA = pinned_input_schema(EdmsListDocumentRecipientsInput)
EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA = pinned_input_schema(EdmsListDocumentIntroductionsInput)
EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA = pinned_input_schema(EdmsListDocumentAdditionalDocumentsInput)
EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA = pinned_input_schema(EdmsListDocumentCommentsInput)
EDMS_LIST_DIRECTORIES_SCHEMA = pinned_input_schema(EdmsListDirectoriesInput)
EDMS_SEARCH_DIRECTORY_SCHEMA = pinned_input_schema(EdmsSearchDirectoryInput)
ANALYTICS_SALES_METRICS_SCHEMA = pinned_input_schema(AnalyticsSalesMetricsInput)

__all__ = [
    "ANALYTICS_PERIOD_MAX_CHARS",
    "ANALYTICS_SALES_METRICS_SCHEMA",
    "EDMS_ARCHIVE_DOCUMENT_SCHEMA",
    "EDMS_ATTACHMENT_CONTENT_BASE64_MAX_CHARS",
    "EDMS_ATTACHMENT_DECODED_MAX_BYTES",
    "EDMS_ATTACHMENT_ID_MAX_CHARS",
    "EDMS_ATTACH_DOCUMENT_FILE_SCHEMA",
    "EDMS_BPMN_ACTIVITY_ID_MAX_CHARS",
    "EDMS_BPMN_START_AFTER_SCHEMA",
    "EDMS_BPMN_START_BEFORE_SCHEMA",
    "EDMS_CREATE_CORRESPONDENT_SCHEMA",
    "EDMS_CREATE_DOCUMENT_SCHEMA",
    "EDMS_DIRECTORY_CATEGORY_MAX_CHARS",
    "EDMS_DIRECTORY_ID_MAX_CHARS",
    "EDMS_DIRECTORY_PAGE_MAX_CHARS",
    "EDMS_DIRECTORY_SEARCH_MAX_CHARS",
    "EDMS_DIRECTORY_SIZE_MAX_CHARS",
    "EDMS_DOCUMENT_ID_MAX_CHARS",
    "EDMS_DOC_CATEGORY_CONST_MAX_CHARS",
    "EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA",
    "EDMS_EMPLOYEE_QUERY_MAX_CHARS",
    "EDMS_FILTER_BOOL_MAX_CHARS",
    "EDMS_FILTER_DATE_MAX_CHARS",
    "EDMS_FILTER_ID_MAX_CHARS",
    "EDMS_FILTER_JSON_MAX_CHARS",
    "EDMS_FILTER_LIST_MAX_CHARS",
    "EDMS_FILTER_NAME_MAX_CHARS",
    "EDMS_FREE_REGISTER_DOCUMENT_SCHEMA",
    "EDMS_GET_CURRENT_USER_SCHEMA",
    "EDMS_GET_DIRECTORY_ITEM_SCHEMA",
    "EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA",
    "EDMS_GET_DOCUMENT_SCHEMA",
    "EDMS_GET_EMPLOYEE_SCHEMA",
    "EDMS_GET_MY_QUEUE_COUNTS_SCHEMA",
    "EDMS_GET_MY_WORK_STATS_SCHEMA",
    "EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA",
    "EDMS_GET_TASK_SCHEMA",
    "EDMS_IDEMPOTENCY_KEY_MAX_CHARS",
    "EDMS_LIST_CUSTOM_VIEWS_SCHEMA",
    "EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA",
    "EDMS_LIST_DIRECTORIES_SCHEMA",
    "EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA",
    "EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA",
    "EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA",
    "EDMS_LIST_DOCUMENT_FACETS_SCHEMA",
    "EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA",
    "EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA",
    "EDMS_LIST_DOCUMENT_TASKS_SCHEMA",
    "EDMS_LIST_RECENT_DOCUMENTS_SCHEMA",
    "EDMS_LIST_RELATED_DOCUMENTS_SCHEMA",
    "EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA",
    "EDMS_PAGE_MAX_CHARS",
    "EDMS_QUERY_MAX_CHARS",
    "EDMS_REGISTER_DOCUMENT_SCHEMA",
    "EDMS_SEARCH_DIRECTORY_SCHEMA",
    "EDMS_SEARCH_DOCUMENTS_SCHEMA",
    "EDMS_SEARCH_EMPLOYEES_SCHEMA",
    "EDMS_SEARCH_TASKS_SCHEMA",
    "EDMS_SIZE_MAX_CHARS",
    "EDMS_TASK_TEXT_MAX_CHARS",
    "AnalyticsSalesMetricsInput",
    "EdmsArchiveDocumentInput",
    "EdmsAttachDocumentFileInput",
    "EdmsBpmnStartAfterInput",
    "EdmsBpmnStartBeforeInput",
    "EdmsCreateCorrespondentInput",
    "EdmsCreateDocumentInput",
    "EdmsDirectoryCategory",
    "EdmsDocInArchive",
    "EdmsDownloadDocumentAttachmentInput",
    "EdmsFreeRegisterDocumentInput",
    "EdmsGetCurrentUserInput",
    "EdmsGetDirectoryItemInput",
    "EdmsGetDocumentInput",
    "EdmsGetDocumentProcessSummaryInput",
    "EdmsGetEmployeeInput",
    "EdmsGetMyQueueCountsInput",
    "EdmsGetMyWorkStatsInput",
    "EdmsGetSavedSearchFilterInput",
    "EdmsGetTaskInput",
    "EdmsListCustomViewsInput",
    "EdmsListDepartmentEmployeesInput",
    "EdmsListDirectoriesInput",
    "EdmsListDocumentAdditionalDocumentsInput",
    "EdmsListDocumentAttachmentsInput",
    "EdmsListDocumentCommentsInput",
    "EdmsListDocumentFacetsInput",
    "EdmsListDocumentIntroductionsInput",
    "EdmsListDocumentRecipientsInput",
    "EdmsListDocumentTasksInput",
    "EdmsListRecentDocumentsInput",
    "EdmsListRelatedDocumentsInput",
    "EdmsListSavedSearchFiltersInput",
    "EdmsRegisterDocumentInput",
    "EdmsSearchDirectoryInput",
    "EdmsSearchDocumentsInput",
    "EdmsSearchEmployeesInput",
    "EdmsSearchTasksInput",
    "pinned_input_schema",
]
