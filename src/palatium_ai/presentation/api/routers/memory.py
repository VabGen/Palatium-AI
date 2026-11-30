# src/palatium_ai/presentation/api/routers/memory.py

"""User-initiated memory save/forget/extract enqueue (HITL-gated, off hot path)."""

from __future__ import annotations

from typing import Literal

import structlog

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from palatium_ai.application.services.hitl_service import HitlInvalidActionError
from palatium_ai.core.security.secret_scanner import SecretScanError
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.domain.policies.memory_namespace import MemoryScopeDeniedError
from palatium_ai.presentation.api.refusal_reasons import (
    MEMORY_DISABLED_FOR_SESSION as MEMORY_DISABLED_FOR_SESSION,
    MEMORY_REQUEST_INVALID as MEMORY_REQUEST_INVALID,
    MEMORY_TEXT_SECRET_DETECTED as MEMORY_TEXT_SECRET_DETECTED,
    MEMORY_UNAVAILABLE as MEMORY_UNAVAILABLE,
)
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal
from palatium_ai.presentation.security.ownership import ensure_session_for_principal

router = APIRouter()
logger = structlog.get_logger(__name__)


class MemorySaveRequest(BaseModel):
    """Request to stage a memory write pending HITL approval."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    entry_key: str = Field(min_length=1, max_length=256)
    namespace_kind: Literal["thread", "user", "org"] = "thread"
    scope_id: str = Field(default="", max_length=128)
    memory_type: Literal["preference", "fact", "incident", "episode"] = "fact"
    contains_pii: bool = False


class MemoryForgetRequest(BaseModel):
    """Request to stage a memory delete pending HITL approval."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    entry_key: str = Field(min_length=1, max_length=256)
    namespace_kind: Literal["thread", "user", "org"] = "thread"
    scope_id: str = Field(default="", max_length=128)


class MemoryExtractRequest(BaseModel):
    """Request to stage sleep-time extract enqueue pending HITL approval."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    extract_task_id: str = Field(
        default="",
        max_length=128,
        description="Optional job id for the extract queue.",
    )


class MemoryClearRequest(BaseModel):
    """Request to stage a full memory clear pending HITL approval (W11)."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)


def _http_error_for_memory_request(exc: Exception) -> HTTPException:
    """Translate a memory-stage refusal into status + machine reason (F28).

    The status comes from the exception **type**, never from its prose: a reworded
    ``scope_id must match …`` message must not flip a security refusal from ``403`` to
    ``400``. The reason, which the client cannot use, is logged rather than sent.
    """
    if isinstance(exc, SecretScanError):
        code = MEMORY_TEXT_SECRET_DETECTED
        http_status = status.HTTP_400_BAD_REQUEST
    elif isinstance(exc, MemoryScopeDeniedError):
        code = exc.code
        http_status = status.HTTP_403_FORBIDDEN
    else:
        code = MEMORY_REQUEST_INVALID
        http_status = status.HTTP_400_BAD_REQUEST
    logger.info(
        "memory.request_rejected",
        code=code,
        reason=str(exc)[:200],
        exc_type=type(exc).__name__,
    )
    return HTTPException(status_code=http_status, detail=code)


@router.post("/save", response_model=HITLCardView)
async def request_memory_save(body: MemorySaveRequest, request: Request) -> HITLCardView:
    """Create HITL card for platform.save_memory; does not write until approve."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    if resources.memory_save_service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=MEMORY_UNAVAILABLE)

    await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="memory_save",
    )

    try:
        return await resources.memory_save_service.request_save(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
            namespace_kind=body.namespace_kind,
            scope_id=body.scope_id,
            entry_key=body.entry_key,
            text=body.text,
            memory_type=body.memory_type,
            contains_pii=body.contains_pii,
        )
    except (ValueError, HitlInvalidActionError) as exc:
        raise _http_error_for_memory_request(exc) from exc


@router.post("/forget", response_model=HITLCardView)
async def request_memory_forget(body: MemoryForgetRequest, request: Request) -> HITLCardView:
    """Create HITL card for platform.forget_memory; does not delete until approve."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    if resources.memory_forget_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MEMORY_UNAVAILABLE,
        )

    await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="memory_forget",
    )

    try:
        return await resources.memory_forget_service.request_forget(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
            namespace_kind=body.namespace_kind,
            scope_id=body.scope_id,
            entry_key=body.entry_key,
        )
    except (ValueError, HitlInvalidActionError) as exc:
        raise _http_error_for_memory_request(exc) from exc


@router.post("/extract", response_model=HITLCardView)
async def request_memory_extract(body: MemoryExtractRequest, request: Request) -> HITLCardView:
    """HITL card for MCP ``extract_transcript_memories`` (not promote)."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    if resources.memory_consolidate_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MEMORY_UNAVAILABLE,
        )

    session = await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="memory_extract",
    )
    if _session_use_memory_disabled(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=MEMORY_DISABLED_FOR_SESSION,
        )

    try:
        return await resources.memory_consolidate_service.request_extract(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
            extract_task_id=body.extract_task_id,
        )
    except (ValueError, HitlInvalidActionError) as exc:
        raise _http_error_for_memory_request(exc) from exc


@router.delete("/clear", response_model=HITLCardView)
async def request_memory_clear(body: MemoryClearRequest, request: Request) -> HITLCardView:
    """HITL card for Clear Memories (Medium purge + async Neo4j cascade)."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    if resources.memory_clear_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MEMORY_UNAVAILABLE,
        )

    await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="memory_clear",
    )

    try:
        return await resources.memory_clear_service.request_clear(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
        )
    except (ValueError, HitlInvalidActionError) as exc:
        raise _http_error_for_memory_request(exc) from exc


def _session_use_memory_disabled(session: object | None) -> bool:
    """Fail-closed for W11 isolation when the last turn set use_memory=false."""
    if session is None:
        return False
    context = getattr(session, "context", None)
    if not isinstance(context, dict):
        return False
    flag = context.get("use_memory")
    return flag is False or flag == "false" or flag == "0"
