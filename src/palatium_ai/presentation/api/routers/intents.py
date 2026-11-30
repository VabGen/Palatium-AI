# src/palatium_ai/presentation/api/routers/intents.py

"""API для классификации намерений."""

from __future__ import annotations

import json

from collections.abc import AsyncIterator
from uuid import UUID

import structlog

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from palatium_ai.application.services.cost_budget import CostBudgetExceededError
from palatium_ai.application.services.kill_switch import KillSwitchEngagedError
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.attachments.errors import (
    AttachmentError,
    AttachmentNotFoundError,
    AttachmentNotUsableError,
    AttachmentThreadRequiredError,
)
from palatium_ai.domain.policies.composer_mode import ComposerModePolicy
from palatium_ai.domain.policies.turn_input import EmptyTurnInputError
from palatium_ai.domain.policies.types import ComposerMode
from palatium_ai.domain.sessions.errors import SessionOwnershipError
from palatium_ai.presentation.api.refusal_reasons import (
    ATTACHMENT_NOT_FOUND,
    ATTACHMENT_NOT_USABLE,
    ATTACHMENT_REFUSED,
    ATTACHMENT_THREAD_REQUIRED,
    SESSION_ACCESS_DENIED,
    TURN_BLOCKED_BY_KILL_SWITCH,
    TURN_COST_BUDGET_EXCEEDED,
)
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal, principal_is_admin

router = APIRouter()
logger = structlog.get_logger(__name__)


class ClassifyIntentRequest(BaseModel):
    """Запрос на классификацию намерения."""

    text: str = Field(min_length=1, max_length=32_000)
    thread_id: str = Field(min_length=1, max_length=128)
    #: Attachments to fold into this turn as fenced untrusted context (020).
    #: Ids must belong to the caller and be ``ready``/``indexed`` already.
    attachment_ids: tuple[UUID, ...] = Field(default_factory=tuple, max_length=5)
    org_id: str | None = Field(
        default=None,
        max_length=128,
        description="Ignored; tenant comes from the JWT principal only.",
    )
    #: Explicit composer chrome (Web Search / Deep Think / Agent). Optional floors.
    composer_mode: ComposerMode | None = Field(
        default=None,
        description="UI mode pill: web_search | deep_think | agent.",
    )
    #: W11 personalization: False = Temporary/Unpersonalized (no Medium/L4 recall or extract).
    use_memory: bool = Field(
        default=True,
        description="When false, durable memory recall and extract are disabled for this turn.",
    )


def _refuse(exc: Exception, *, http_status: int, code: str) -> HTTPException:
    """Typed refusal: the status is a fact of the class, the body is a token (F29).

    The message of the exception is *operator* text — it can carry a tenant key, a cost
    figure, an attachment UUID or the internal state of a row, and the client paints the
    turn failure inside the assistant's bubble. So it is logged (bounded) instead of sent,
    and the person reads the catalog sentence for ``code``.
    """
    logger.info(
        "turn.request_rejected",
        code=code,
        status=http_status,
        reason=str(exc)[:200],
        exc_type=type(exc).__name__,
    )
    return HTTPException(status_code=http_status, detail=code)


def _map_runtime_error(exc: Exception) -> HTTPException:
    if isinstance(exc, KillSwitchEngagedError):
        return _refuse(exc, http_status=status.HTTP_503_SERVICE_UNAVAILABLE, code=TURN_BLOCKED_BY_KILL_SWITCH)
    if isinstance(exc, CostBudgetExceededError):
        return _refuse(exc, http_status=status.HTTP_402_PAYMENT_REQUIRED, code=TURN_COST_BUDGET_EXCEEDED)
    if isinstance(exc, SessionOwnershipError):
        return _refuse(exc, http_status=status.HTTP_403_FORBIDDEN, code=SESSION_ACCESS_DENIED)
    if isinstance(exc, AttachmentNotFoundError):
        return _refuse(exc, http_status=status.HTTP_404_NOT_FOUND, code=ATTACHMENT_NOT_FOUND)
    if isinstance(exc, AttachmentNotUsableError):
        return _refuse(exc, http_status=status.HTTP_409_CONFLICT, code=ATTACHMENT_NOT_USABLE)
    if isinstance(exc, AttachmentThreadRequiredError):
        return _refuse(exc, http_status=status.HTTP_422_UNPROCESSABLE_CONTENT, code=ATTACHMENT_THREAD_REQUIRED)
    if isinstance(exc, EmptyTurnInputError):
        # F27: the message carried no words. ``str(exc)`` is the machine reason
        # (``empty_turn_text``), never a sentence — the client owns the localized copy
        # (``error.emptyMessage``), the same rule F25 set for every server string.
        return _refuse(exc, http_status=status.HTTP_422_UNPROCESSABLE_CONTENT, code=str(exc))
    if isinstance(exc, AttachmentError):
        return _refuse(exc, http_status=status.HTTP_400_BAD_REQUEST, code=ATTACHMENT_REFUSED)
    raise exc


@router.post("/classify", response_model=IntentTaskResult)
async def classify_intent(body: ClassifyIntentRequest, request: Request) -> IntentTaskResult:
    """Классифицирует пользовательскую задачу на platform-level task kind."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    try:
        return await resources.intent_service.classify(
            text=body.text,
            thread_id=body.thread_id,
            user_id=principal.subject,
            org_id=principal.org_id,
            is_admin=principal_is_admin(request, principal),
            attachment_ids=list(body.attachment_ids),
            composer_mode=ComposerModePolicy.coerce(body.composer_mode),
            use_memory=body.use_memory,
        )
    except (
        KillSwitchEngagedError,
        CostBudgetExceededError,
        SessionOwnershipError,
        EmptyTurnInputError,
        AttachmentError,
    ) as exc:
        raise _map_runtime_error(exc) from exc


@router.post("/process", response_model=FormatterTaskResult)
async def process_intent(body: ClassifyIntentRequest, request: Request) -> FormatterTaskResult:
    """Прогоняет полный конвейер и возвращает финально отформатированный ответ."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)
    try:
        return await resources.intent_service.process(
            text=body.text,
            thread_id=body.thread_id,
            user_id=principal.subject,
            org_id=principal.org_id,
            is_admin=principal_is_admin(request, principal),
            attachment_ids=list(body.attachment_ids),
            composer_mode=ComposerModePolicy.coerce(body.composer_mode),
            use_memory=body.use_memory,
        )
    except (
        KillSwitchEngagedError,
        CostBudgetExceededError,
        SessionOwnershipError,
        EmptyTurnInputError,
        AttachmentError,
    ) as exc:
        raise _map_runtime_error(exc) from exc


@router.post("/process/stream")
async def process_intent_stream(body: ClassifyIntentRequest, request: Request) -> StreamingResponse:
    """SSE stream: hop / answer_delta / result, then terminal ``done`` (Streaming 2026)."""
    principal = get_principal(request)
    resources = get_app_resources(request.app)

    async def event_gen() -> AsyncIterator[str]:
        stream = resources.intent_service.process_stream(
            text=body.text,
            thread_id=body.thread_id,
            user_id=principal.subject,
            org_id=principal.org_id,
            is_admin=principal_is_admin(request, principal),
            attachment_ids=list(body.attachment_ids),
            composer_mode=ComposerModePolicy.coerce(body.composer_mode),
            use_memory=body.use_memory,
        )
        emit_done = False
        try:
            async for event in stream:
                if await request.is_disconnected():
                    await stream.aclose()
                    return
                name = str(event.get("event", "message"))
                payload = {k: v for k, v in event.items() if k != "event"}
                yield f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            emit_done = True
        except (
            KillSwitchEngagedError,
            CostBudgetExceededError,
            SessionOwnershipError,
            EmptyTurnInputError,
            AttachmentError,
        ) as exc:
            mapped = _map_runtime_error(exc)
            err_payload = json.dumps(
                {"detail": mapped.detail, "status_code": mapped.status_code},
                ensure_ascii=False,
            )
            yield f"event: error\ndata: {err_payload}\n\n"
            emit_done = True
        finally:
            if emit_done and not await request.is_disconnected():
                yield "event: done\ndata: {}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
