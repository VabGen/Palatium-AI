# src/palatium_ai/presentation/api/routers/attachments.py

"""Attachment intake, scan status and HITL-gated knowledge indexing (020)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints, model_validator

from palatium_ai.core.types.citations import CITATION_QUOTE_MAX_CHARS
from palatium_ai.domain.attachments.citation_lookup import CitationTextState
from palatium_ai.domain.attachments.errors import (
    AttachmentConnectorUnavailableError,
    AttachmentContentMissingError,
    AttachmentError,
    AttachmentModeMismatchError,
    AttachmentNotFoundError,
    AttachmentNotUsableError,
    AttachmentPreviewFailedError,
    AttachmentPreviewUnsupportedError,
    AttachmentRestoreNotAllowedError,
    AttachmentThreadRequiredError,
    AttachmentUploadTooLargeError,
)
from palatium_ai.domain.attachments.preview import PreviewDocument
from palatium_ai.domain.content.citations import CitationAnchor, CitationLocateOutcome
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.domain.sessions.errors import SessionOwnershipError
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal
from palatium_ai.presentation.security.ownership import (
    assert_thread_tenant_access,
    ensure_session_for_principal,
    load_session_for_principal,
)

if TYPE_CHECKING:
    # Type-only: presentation may not import application at runtime (000).
    from palatium_ai.application.services.attachment_service import AttachmentService
    from palatium_ai.domain.attachments.models import Attachment

router = APIRouter()

AttachmentStatus = Literal[
    "pending",
    "uploaded",
    "scanning",
    "ready",
    "quarantined",
    "rejected",
    "expired",
    "indexed",
]

#: A dialog thread id is non-blank by contract: a whitespace-only value would
#: create an attach row that no read path can ever bind (020, 055).
ThreadId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class InitUploadRequest(BaseModel):
    """Client-declared metadata for an upload that will be PUT straight to storage."""

    model_config = {"frozen": True}

    thread_id: ThreadId
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)
    #: ``attach`` = usable for this dialog turn; ``index`` = knowledge candidate
    #: that still needs an approved HITL card before anything is written (020).
    mode: Literal["attach", "index"] = "attach"
    #: Optional client TTL (Claude Files API parity). Clamped to mode policy max (W6 G16).
    expires_in_seconds: int | None = Field(default=None, ge=3600, le=7_776_000)
    #: Project KB scope for ``mode=index`` only (G09); ignored for ``attach``.
    project_id: str | None = Field(default=None, max_length=64)


class InitUploadResponse(BaseModel):
    """Presigned PUT target plus the attachment identity the client must reuse."""

    model_config = {"frozen": True}

    attachment_id: UUID
    upload_url: str
    expires_at: datetime
    mode: Literal["attach", "index"]


class AttachmentResponse(BaseModel):
    """Attachment state as the client sees it; never exposes blob keys (020)."""

    model_config = {"frozen": True}

    attachment_id: UUID
    thread_id: str | None = None
    filename: str
    mime_type: str
    size_bytes: int
    mode: Literal["attach", "index"]
    #: Bytes provenance (ADR-0040): ``uploaded`` / ``generated`` / ``sandbox``.
    origin: Literal["uploaded", "generated", "sandbox"] = "uploaded"
    #: ``FormatterTaskResult.task_id`` the file was rendered from (generated only).
    source_task_id: str | None = None
    status: AttachmentStatus
    page_count: int | None = None
    rejection_reason: str | None = None
    error: str | None = None
    created_at: datetime
    expires_at: datetime | None = None
    project_id: str | None = None
    contains_pii: bool = False
    ocr_applied: bool | None = None
    extract_status: str | None = None
    extracted_chars: int | None = None


class AttachmentListResponse(BaseModel):
    model_config = {"frozen": True}

    thread_id: str
    items: tuple[AttachmentResponse, ...] = ()


class AttachmentSweepResponse(BaseModel):
    """Counters from one retention pass over the caller's own attachments (060)."""

    model_config = {"frozen": True}

    considered: int = Field(ge=0)
    purged: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)


class FinalizeChunksRequest(BaseModel):
    """How many staged parts to concatenate (indices ``0 .. chunk_count-1``)."""

    model_config = {"frozen": True}

    chunk_count: int = Field(gt=0, le=10_000)


class IndexRequest(BaseModel):
    """Request the HITL card for durable knowledge ingestion."""

    model_config = {"frozen": True}

    thread_id: ThreadId
    document_title: str | None = Field(default=None, max_length=256)


class RestoreRequest(BaseModel):
    """Request manager HITL approval to restore injection-quarantined attachment."""

    model_config = {"frozen": True}

    thread_id: ThreadId


class AnalyzeRequest(BaseModel):
    """Request HITL approval for local tabular analysis (G15)."""

    model_config = {"frozen": True}

    thread_id: ThreadId
    instruction: str = Field(min_length=1, max_length=4_000)


class ConnectorSourceResponse(BaseModel):
    """One external import source from the connector catalog (G10)."""

    model_config = {"frozen": True}

    id: str
    kind: str
    label: str
    available: bool
    reason: str = ""


class ConnectorListResponse(BaseModel):
    model_config = {"frozen": True}

    items: tuple[ConnectorSourceResponse, ...] = ()


class ConnectorImportRequest(BaseModel):
    """Client intent to import a remote document via a catalogued connector (G10)."""

    model_config = {"frozen": True}

    thread_id: ThreadId
    remote_ref: str = Field(min_length=1, max_length=512)
    project_id: str | None = Field(default=None, max_length=128)


class AttachmentComplianceItem(BaseModel):
    """One attachment row in a compliance export (metadata only)."""

    model_config = {"frozen": True}

    id: UUID
    filename: str
    mime_type: str
    status: AttachmentStatus
    rejection_reason: str | None = None
    created_at: datetime
    expires_at: datetime | None = None
    page_count: int | None = None
    size_bytes: int = Field(ge=0)
    contains_pii: bool = False


class AttachmentComplianceExportResponse(BaseModel):
    """Metadata-only compliance listing (no blob keys, no extracted text)."""

    model_config = {"frozen": True}

    thread_id: str
    items: tuple[AttachmentComplianceItem, ...] = ()


def _to_response(attachment: Attachment) -> AttachmentResponse:
    """Map a domain ``Attachment`` onto the client-facing view."""
    return AttachmentResponse(
        attachment_id=attachment.id,
        thread_id=attachment.thread_id,
        filename=attachment.filename,
        mime_type=attachment.mime_type,
        size_bytes=attachment.size_bytes,
        mode=attachment.mode,
        origin=attachment.origin,
        source_task_id=attachment.source_task_id,
        status=attachment.status,
        page_count=attachment.page_count,
        rejection_reason=attachment.rejection_reason,
        error=attachment.error,
        created_at=attachment.created_at,
        expires_at=attachment.expires_at,
        project_id=attachment.project_id,
        contains_pii=attachment.contains_pii,
        ocr_applied=attachment.ocr_applied,
        extract_status=attachment.extract_status,
        extracted_chars=attachment.extracted_chars,
    )


def _attachment_service(request: Request) -> AttachmentService:
    """Resolve the service or answer 503 — never ``None`` leaking into handlers."""
    resources = get_app_resources(request.app)
    service = resources.attachment_service
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Attachments are disabled",
        )
    return service


def _error_status(exc: AttachmentError) -> int:
    """Map typed attachment errors onto HTTP status codes."""
    if isinstance(exc, AttachmentNotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, AttachmentConnectorUnavailableError):
        return status.HTTP_501_NOT_IMPLEMENTED
    if isinstance(
        exc,
        (AttachmentModeMismatchError, AttachmentNotUsableError, AttachmentRestoreNotAllowedError),
    ):
        return status.HTTP_409_CONFLICT
    if isinstance(exc, AttachmentThreadRequiredError):
        # A malformed request rather than a state conflict: an ``attach`` upload has
        # no meaning without the dialog it belongs to (020, P0-A).
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if isinstance(exc, AttachmentPreviewUnsupportedError):
        # Known file, no projector: the client keeps the download affordance.
        return status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    if isinstance(exc, AttachmentPreviewFailedError):
        # The type is supported but the bytes are unreadable (corrupt/encrypted).
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    return status.HTTP_400_BAD_REQUEST


async def _read_body_capped(request: Request, *, max_bytes: int) -> bytes:
    """Read the request body, refusing to buffer more than ``max_bytes`` (020, 080).

    ``Content-Length`` is checked first as a cheap early exit, but it is a client
    claim, so the cap is enforced again while streaming: a lying or absent header
    must not make the API hold an unbounded payload in memory.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"upload exceeds the {max_bytes} byte cap",
        )

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"upload exceeds the {max_bytes} byte cap",
            )
    return bytes(body)


async def _bind_thread_for_hitl(
    *,
    request: Request,
    thread_id: str,
    last_operation: str,
) -> None:
    """Owner-check the thread and ensure a session row exists before minting HITL.

    Attachments are often the first action on a client-minted thread (no chat yet).
    ``load_session_for_principal(..., allow_missing=True)`` alone leaves no row, so
    later ``GET /hitl/{card_id}`` (``allow_missing=False``) returns 404 Session not
    found after a successful restore/index toast (055).
    """
    await ensure_session_for_principal(
        request=request,
        principal=get_principal(request),
        session_service=get_app_resources(request.app).session_service,
        thread_id=thread_id,
        last_operation=last_operation,
    )


@router.post("/init", response_model=InitUploadResponse, status_code=status.HTTP_201_CREATED)
async def init_upload(body: InitUploadRequest, request: Request) -> InitUploadResponse:
    """Validate intake and issue a presigned PUT URL for the raw bytes."""
    principal = get_principal(request)
    service = _attachment_service(request)

    # Fresh threads may not have a session yet: the client generates the thread id
    # and the first message is what creates it. Attaching a file before that first
    # message is legitimate, so a missing session is allowed here exactly as on the
    # intent path (IntentService.classify); an existing thread is still owner-checked.
    await load_session_for_principal(
        request=request,
        principal=principal,
        session_service=get_app_resources(request.app).session_service,
        thread_id=body.thread_id,
        allow_missing=True,
    )

    try:
        ticket = await service.init_upload(
            user_id=principal.subject,
            filename=body.filename,
            mime_type=body.mime_type,
            size_bytes=body.size_bytes,
            mode=body.mode,
            thread_id=body.thread_id,
            expires_in_seconds=body.expires_in_seconds,
            project_id=body.project_id,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc

    return InitUploadResponse(
        attachment_id=ticket.attachment_id,
        upload_url=ticket.upload_url,
        expires_at=ticket.expires_at,
        mode=body.mode,
    )


@router.post("/{attachment_id}/complete", response_model=AttachmentResponse)
async def complete_upload(attachment_id: UUID, request: Request) -> AttachmentResponse:
    """Run the scan/parse/injection pipeline once the blob is actually present."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        attachment = await service.complete_upload(
            attachment_id=attachment_id,
            user_id=principal.subject,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


@router.post("/{attachment_id}/reingest", status_code=status.HTTP_202_ACCEPTED, response_model=AttachmentResponse)
async def reingest_attachment(attachment_id: UUID, request: Request) -> AttachmentResponse:
    """Re-run parse/OCR on an existing owner blob (on-demand; no bulk backfill)."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        attachment = await service.reingest(
            attachment_id=attachment_id,
            user_id=principal.subject,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


@router.put("/{attachment_id}/content", response_model=AttachmentResponse)
async def upload_attachment_content(attachment_id: UUID, request: Request) -> AttachmentResponse:
    """Accept the raw bytes through the API instead of the presigned URL (020).

    ``POST /init`` remains the primary path: it hands back a presigned PUT and the
    bytes never touch this process. This route covers the two cases where that is
    not possible — a backend whose URL has no HTTP surface of its own (the
    in-process dev store) and a deployment that keeps object storage off the
    client's network. It reuses the same row, the same cap and the same pipeline:
    the object is written as ``uploaded`` and stays unusable until
    ``POST /{id}/complete`` re-reads the size from storage and scans it.

    The body is stored with the MIME type the row was accepted with, because that
    pair was already validated by intake policy; a body that disagrees with it is
    caught by the parser and refused (fail closed).
    """
    principal = get_principal(request)
    service = _attachment_service(request)

    data = await _read_body_capped(request, max_bytes=service.max_upload_bytes)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="upload body is empty",
        )

    try:
        attachment = await service.receive_upload(
            attachment_id=attachment_id,
            user_id=principal.subject,
            data=data,
        )
    except AttachmentUploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


@router.post("/{attachment_id}/chunks/{chunk_index}", response_model=AttachmentResponse)
async def upload_attachment_chunk(
    attachment_id: UUID,
    chunk_index: int,
    request: Request,
) -> AttachmentResponse:
    """Stage one part of a resumable upload (see ``POST …/chunks/finalize``)."""
    if chunk_index < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="chunk index must be non-negative")
    principal = get_principal(request)
    service = _attachment_service(request)

    data = await _read_body_capped(request, max_bytes=service.max_chunk_bytes)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="chunk body is empty",
        )

    try:
        await service.put_upload_chunk(
            attachment_id=attachment_id,
            user_id=principal.subject,
            chunk_index=chunk_index,
            data=data,
        )
        attachment = await service.get(attachment_id=attachment_id, user_id=principal.subject)
    except AttachmentUploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


@router.post("/{attachment_id}/chunks/finalize", response_model=AttachmentResponse)
async def finalize_attachment_chunks(
    attachment_id: UUID,
    body: FinalizeChunksRequest,
    request: Request,
) -> AttachmentResponse:
    """Concatenate staged parts into the attachment blob (then call ``/complete``)."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        attachment = await service.finalize_chunked_upload(
            attachment_id=attachment_id,
            user_id=principal.subject,
            chunk_count=body.chunk_count,
        )
    except AttachmentUploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


@router.get("", response_model=AttachmentListResponse)
async def list_attachments(thread_id: str, request: Request) -> AttachmentListResponse:
    """List the caller's attachments for one owned thread."""
    principal = get_principal(request)
    service = _attachment_service(request)

    # A thread with no session simply has no attachments yet (client-generated id
    # before the first turn); an existing thread is still owner-checked.
    await load_session_for_principal(
        request=request,
        principal=principal,
        session_service=get_app_resources(request.app).session_service,
        thread_id=thread_id,
        allow_missing=True,
    )

    try:
        items = await service.list_for_thread(thread_id=thread_id, user_id=principal.subject)
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return AttachmentListResponse(
        thread_id=thread_id,
        items=tuple(_to_response(item) for item in items),
    )


@router.post("/sweep", response_model=AttachmentSweepResponse)
async def sweep_attachments(request: Request) -> AttachmentSweepResponse:
    """Reclaim the caller's expired attachments and their stored objects (020, 060).

    Exposed per owner rather than as a global maintenance call: ``attachments`` is
    under ``FORCE ROW LEVEL SECURITY``, so the app role cannot see other tenants'
    rows, and this endpoint must therefore never be read as a full-system purge.
    """
    principal = get_principal(request)
    service = _attachment_service(request)

    result = await service.sweep_expired(user_id=principal.subject)
    return AttachmentSweepResponse(
        considered=result.considered,
        purged=result.purged,
        failed=result.failed,
        skipped=result.skipped,
    )


@router.get("/compliance-export", response_model=AttachmentComplianceExportResponse)
async def compliance_export(thread_id: str, request: Request) -> AttachmentComplianceExportResponse:
    """List attachment metadata for a thread (manager/admin only; no content bytes)."""
    principal = get_principal(request)
    security = request.app.state.security_config
    if not principal.has_any_role(security.manager_role_set):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Manager role required",
        )
    service = _attachment_service(request)
    session_service = get_app_resources(request.app).session_service
    session = await session_service.get_session(thread_id=thread_id)
    if session is None or not session.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    assert_thread_tenant_access(
        request=request,
        principal=principal,
        thread_context=session.context,
        thread_owner_id=session.user_id,
    )

    records = await service.compliance_export_for_thread(
        thread_id=thread_id,
        owner_user_id=session.user_id,
    )
    items = tuple(AttachmentComplianceItem.model_validate(record.model_dump()) for record in records)
    return AttachmentComplianceExportResponse(thread_id=thread_id, items=items)


@router.get("/connectors", response_model=ConnectorListResponse)
async def list_attachment_connectors(request: Request) -> ConnectorListResponse:
    """List discoverable external import sources (G10; EDMS-first, disabled until 092)."""
    principal = get_principal(request)
    service = _attachment_service(request)
    items = await service.list_connector_sources(
        user_id=principal.subject,
        org_id=(principal.org_id or "").strip(),
    )
    return ConnectorListResponse(
        items=tuple(
            ConnectorSourceResponse(
                id=str(getattr(item, "id", "")),
                kind=str(getattr(item, "kind", "other")),
                label=str(getattr(item, "label", "")),
                available=bool(getattr(item, "available", False)),
                reason=str(getattr(item, "reason", "")),
            )
            for item in items
        ),
    )


@router.post("/connectors/{connector_id}/import", status_code=status.HTTP_501_NOT_IMPLEMENTED)
async def import_via_attachment_connector(
    connector_id: str,
    body: ConnectorImportRequest,
    request: Request,
) -> None:
    """Fail-closed import seam (G10). Returns 501 until EDMS MCP import is wired (092)."""
    principal = get_principal(request)
    service = _attachment_service(request)
    try:
        await service.request_connector_import(
            connector_id=connector_id,
            remote_ref=body.remote_ref,
            user_id=principal.subject,
            org_id=(principal.org_id or "").strip(),
            thread_id=body.thread_id,
            project_id=body.project_id,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc


@router.get("/{attachment_id}", response_model=AttachmentResponse)
async def get_attachment(attachment_id: UUID, request: Request) -> AttachmentResponse:
    """Return one attachment owned by the caller."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        attachment = await service.get(
            attachment_id=attachment_id,
            user_id=principal.subject,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _to_response(attachment)


class AttachmentDownloadResponse(BaseModel):
    """Presigned GET metadata; never includes storage keys (020)."""

    model_config = {"frozen": True}

    attachment_id: UUID
    download_url: str
    filename: str
    mime_type: str
    expires_at: datetime
    size_bytes: int = Field(ge=0)


class CitationLocateRequest(BaseModel):
    """A cited quote plus the provider's hint about where it sits (W3b-2).

    ``quote`` is required: without it nothing can be verified, and an offset alone has
    already proven unreliable (fence prefix + budget trimming shift every position).
    """

    model_config = {"frozen": True}

    quote: str = Field(min_length=1, max_length=CITATION_QUOTE_MAX_CHARS)
    #: Characters in the source as the provider reported them — a hint, cross-checked.
    source_range: tuple[int, int] | None = None
    #: The provider space the range belongs to; anything but ``char_location`` is not
    #: usable as a character offset and is ignored by the locator.
    anchor: CitationAnchor = "char_location"

    @model_validator(mode="after")
    def _range_is_a_span(self) -> CitationLocateRequest:
        span = self.source_range
        if span is not None and (span[0] < 0 or span[1] <= span[0]):
            raise ValueError("source_range must satisfy 0 <= start < end")
        return self


class CitationLocateResponse(BaseModel):
    """Bounded window of the source around the located span; never the whole file."""

    model_config = {"frozen": True}

    attachment_id: UUID
    filename: str
    outcome: CitationLocateOutcome
    start: int | None = None
    end: int | None = None
    window_start: int
    window_end: int
    text: str
    total_chars: int
    text_state: CitationTextState


@router.get("/{attachment_id}/download", response_model=AttachmentDownloadResponse)
async def download_attachment(attachment_id: UUID, request: Request) -> AttachmentDownloadResponse:
    """Issue a short-lived download URL for a ready/indexed original (owner only)."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        ticket = await service.issue_download(
            attachment_id=attachment_id,
            user_id=principal.subject,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return AttachmentDownloadResponse(
        attachment_id=ticket.attachment_id,
        download_url=ticket.download_url,
        filename=ticket.filename,
        mime_type=ticket.mime_type,
        expires_at=ticket.expires_at,
        size_bytes=ticket.size_bytes,
    )


@router.get("/{attachment_id}/preview", response_model=PreviewDocument)
async def preview_attachment(attachment_id: UUID, request: Request) -> PreviewDocument:
    """Project DOCX/XLSX/CSV/MD/TXT into typed blocks for the side rail.

    GET carries no document body (unlike citation-locate), so the projection is
    safe to cache at the proxy level; ownership is enforced by the service before
    a single byte is read, and foreign ids answer exactly like missing ones.
    """
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        return await service.preview_document(
            attachment_id=attachment_id,
            user_id=principal.subject,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc


@router.post("/{attachment_id}/citation-locate", response_model=CitationLocateResponse)
async def locate_citation(
    attachment_id: UUID,
    body: CitationLocateRequest,
    request: Request,
    response: Response,
) -> CitationLocateResponse:
    """Return the bounded source slice around a cited quote (W3b-2).

    POST because the payload carries a verbatim fragment of the user's document: in a
    query string it would land in proxy access logs and browser history (020). The
    call has no side effects — the verb is about the body, not a mutation.
    """
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        lookup = await service.locate_citation(
            attachment_id=attachment_id,
            user_id=principal.subject,
            quote=body.quote,
            declared_range=body.source_range,
            anchor=body.anchor,
        )
    except AttachmentNotFoundError as exc:
        # Foreign and missing are the same answer: distinguishing them would turn the
        # endpoint into an existence oracle for other users' attachments (020).
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="attachment not found") from exc
    except AttachmentContentMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="attachment has no extracted text",
        ) from exc
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc

    # The fragment is confidential document text; no shared cache may keep it (020).
    response.headers["Cache-Control"] = "no-store"
    return CitationLocateResponse(
        attachment_id=lookup.attachment_id,
        filename=lookup.filename,
        outcome=lookup.outcome,
        start=lookup.start,
        end=lookup.end,
        window_start=lookup.window_start,
        window_end=lookup.window_end,
        text=lookup.text,
        total_chars=lookup.total_chars,
        text_state=lookup.text_state,
    )


@router.post("/{attachment_id}/index", response_model=HITLCardView)
async def request_index(
    attachment_id: UUID,
    body: IndexRequest,
    request: Request,
) -> HITLCardView:
    """Mint the HITL card for ``platform.ingest_document`` (020, 070).

    Nothing is written to the knowledge base here: the card is returned, and the
    write only happens when the user approves it through ``/api/hitl``.
    """
    principal = get_principal(request)
    service = _attachment_service(request)

    await _bind_thread_for_hitl(
        request=request,
        thread_id=body.thread_id,
        last_operation="attachment_index_requested",
    )

    try:
        card = await service.request_index(
            attachment_id=attachment_id,
            user_id=principal.subject,
            thread_id=body.thread_id,
            org_id=principal.org_id,
            document_title=body.document_title,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return card.without_secrets()


@router.post("/{attachment_id}/restore-request", response_model=HITLCardView)
async def request_quarantine_restore(
    attachment_id: UUID,
    body: RestoreRequest,
    request: Request,
) -> HITLCardView:
    """Mint HITL approval for manager override of injection quarantine (020)."""
    principal = get_principal(request)
    service = _attachment_service(request)

    await _bind_thread_for_hitl(
        request=request,
        thread_id=body.thread_id,
        last_operation="attachment_restore_requested",
    )

    try:
        card = await service.request_quarantine_restore(
            attachment_id=attachment_id,
            user_id=principal.subject,
            thread_id=body.thread_id,
            org_id=principal.org_id,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return card.without_secrets()


@router.post("/{attachment_id}/analyze-request", response_model=HITLCardView)
async def request_attachment_analysis(
    attachment_id: UUID,
    body: AnalyzeRequest,
    request: Request,
) -> HITLCardView:
    """Mint HITL approval for local CSV/XLSX analysis (G15 ADA path)."""
    principal = get_principal(request)
    service = _attachment_service(request)

    await _bind_thread_for_hitl(
        request=request,
        thread_id=body.thread_id,
        last_operation="attachment_analyze_requested",
    )

    try:
        card = await service.request_analysis(
            attachment_id=attachment_id,
            user_id=principal.subject,
            thread_id=body.thread_id,
            org_id=principal.org_id,
            instruction=body.instruction,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return card.without_secrets()


@router.delete("/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attachment(attachment_id: UUID, request: Request) -> None:
    """Delete the row and both blobs for an owned attachment."""
    principal = get_principal(request)
    service = _attachment_service(request)

    try:
        await service.delete(attachment_id=attachment_id, user_id=principal.subject)
    except AttachmentError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc


__all__ = [
    "AttachmentComplianceExportResponse",
    "AttachmentDownloadResponse",
    "AttachmentListResponse",
    "AttachmentResponse",
    "AttachmentSweepResponse",
    "FinalizeChunksRequest",
    "IndexRequest",
    "InitUploadRequest",
    "InitUploadResponse",
    "RestoreRequest",
    "SessionOwnershipError",
    "router",
]
