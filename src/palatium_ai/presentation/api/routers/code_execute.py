# src/palatium_ai/presentation/api/routers/code_execute.py

"""User-initiated Python Run: click runs it (ADR 0044), card path kept for step-up."""

from __future__ import annotations

import structlog

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from palatium_ai.application.services.code_execute_service import CodeExecuteStepUpRequiredError
from palatium_ai.application.services.hitl_respond_facade import code_execute_result_document
from palatium_ai.application.services.hitl_service import HitlInvalidActionError
from palatium_ai.application.services.session_locale import resolve_thread_response_locale
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.presentation.api.refusal_reasons import (
    CODE_EXECUTE_DISABLED,
    CODE_EXECUTE_REQUEST_INVALID,
    CODE_EXECUTE_STEP_UP_REQUIRED,
    CODE_EXECUTE_UNAVAILABLE,
)
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal
from palatium_ai.presentation.security.ownership import ensure_session_for_principal

router = APIRouter()
logger = structlog.get_logger(__name__)


class CodeExecuteRequest(BaseModel):
    """Run request: the fence source plus already-owned attachment ids."""

    model_config = {"frozen": True}

    thread_id: str = Field(min_length=1, max_length=128)
    source_text: str = Field(min_length=1, max_length=200_000)
    attachment_ids: tuple[str, ...] = Field(default=())


class CodeExecuteRunView(BaseModel):
    """Answer body for a Run click: outcome plus the rendered stdout/stderr document."""

    model_config = {"frozen": True}

    task_id: str
    job_id: str
    outcome: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    document: ContentDocument


@router.post("/run", response_model=HITLCardView)
async def request_code_execute(body: CodeExecuteRequest, request: Request) -> HITLCardView:
    """Create HITL card for platform.code_execute; does not run until approve."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    if resources.code_execute_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=CODE_EXECUTE_UNAVAILABLE,
        )

    await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="code_execute",
    )

    try:
        return await resources.code_execute_service.request_run(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
            source_text=body.source_text,
            attachment_ids=body.attachment_ids,
        )
    except PermissionError as exc:
        logger.info("code_execute.disabled", reason=str(exc)[:200])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=CODE_EXECUTE_DISABLED,
        ) from exc
    except (ValueError, HitlInvalidActionError) as exc:
        logger.info(
            "code_execute.request_rejected",
            reason=str(exc)[:200],
            exc_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CODE_EXECUTE_REQUEST_INVALID,
        ) from exc


@router.post("/execute", response_model=CodeExecuteRunView)
async def execute_code(body: CodeExecuteRequest, request: Request) -> CodeExecuteRunView:
    """Run Python from the Run click itself — no second approval card (ADR 0044).

    The click is the user's explicit consent, so this path executes in the same isolated
    sandbox the card approve used (same hash bind, TTL, caps, sanitize, audit) and
    returns the answer body directly. The card path stays for callers that have no
    click (``POST /run``).
    """
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    service = resources.code_execute_service
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=CODE_EXECUTE_UNAVAILABLE,
        )

    await ensure_session_for_principal(
        request=request,
        principal=principal,
        session_service=resources.session_service,
        thread_id=body.thread_id,
        last_operation="code_execute",
    )

    try:
        payload = await service.run_now(
            thread_id=body.thread_id,
            owner_user_id=principal.subject,
            org_id=principal.org_id,
            source_text=body.source_text,
            attachment_ids=body.attachment_ids,
        )
    except CodeExecuteStepUpRequiredError as exc:
        logger.info("code_execute.step_up_required", thread_id=body.thread_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CODE_EXECUTE_STEP_UP_REQUIRED,
        ) from exc
    except PermissionError as exc:
        logger.info("code_execute.disabled", reason=str(exc)[:200])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=CODE_EXECUTE_DISABLED,
        ) from exc
    except (ValueError, HitlInvalidActionError) as exc:
        logger.info(
            "code_execute.request_rejected",
            reason=str(exc)[:200],
            exc_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CODE_EXECUTE_REQUEST_INVALID,
        ) from exc
    except RuntimeError as exc:
        logger.warning("code_execute.run_failed", reason=str(exc)[:200])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=CODE_EXECUTE_UNAVAILABLE,
        ) from exc

    task_id = str(payload.get("task_id") or "")
    locale = await resolve_thread_response_locale(
        resources.session_service,
        thread_id=body.thread_id,
    )
    rendered = code_execute_result_document(
        task_id=task_id,
        payload=payload,
        locale=locale,
    )
    if rendered is None or rendered.output is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=CODE_EXECUTE_UNAVAILABLE,
        )
    exit_code = payload.get("exit_code")
    return CodeExecuteRunView(
        task_id=task_id,
        job_id=str(payload.get("job_id") or ""),
        outcome=str(payload.get("outcome") or "error"),
        exit_code=exit_code if isinstance(exit_code, int) else None,
        stdout=str(payload.get("stdout") or ""),
        stderr=str(payload.get("stderr") or ""),
        document=rendered.output,
    )
