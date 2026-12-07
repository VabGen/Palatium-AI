# src/palatium_ai/application/services/code_execute_service.py

"""User-initiated Python Run with HITL hash bind (ADR 0029 / 020 / 070)."""

from __future__ import annotations

import json

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from palatium_ai.application.services.code_execute_sanitize import (
    fence_sandbox_output,
    sanitize_sandbox_stream,
)
from palatium_ai.application.tools.mcp import MCPToolCallParams, call_mcp_tool
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.payload import CodeExecutePendingPayload
from palatium_ai.domain.code_execute.staging import AttachmentOwnerGate
from palatium_ai.domain.code_execute.types import CODE_EXECUTE_OUTCOMES, CodeExecuteLimits
from palatium_ai.domain.hitl.cards import HITLCardView
from palatium_ai.domain.mcp.tool_policy import risk_score_for_tier

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

logger = get_logger(__name__)

_PENDING_PREFIX = "code_exec:pending:"
_PLATFORM_SERVER = "platform"
_TOOL = "code_execute"
CODE_EXEC_TASK_PREFIX = "code-exec-"

# Re-export for callers that imported the gate from this module.
__all__ = [
    "CODE_EXEC_TASK_PREFIX",
    "AttachmentOwnerGate",
    "CodeExecuteService",
    "CodeExecuteStepUpRequiredError",
]


class CodeExecuteStepUpRequiredError(RuntimeError):
    """Step-up is mandatory in this deployment, so a click cannot replace the card.

    Raised before anything is stashed: the caller falls back to ``request_run`` and the
    user completes the MFA-bound approve, which is re-authentication rather than a
    redundant confirmation.
    """


class CodeExecuteService:
    """Mint HITL card for Run; sandbox runs only after approve with matching hash."""

    def __init__(
        self,
        *,
        hitl_service: HitlService,
        mcp_registry: MCPRegistryPort,
        enabled: bool,
        image_digest: str,
        hitl_ttl_seconds: int,
        limits: CodeExecuteLimits,
        redis_client: Redis | None = None,
        mcp_tool_call_repository: McpToolCallRecorderPort | None = None,
        attachment_gate: AttachmentOwnerGate | None = None,
    ) -> None:
        self._hitl = hitl_service
        self._mcp_registry = mcp_registry
        self._enabled = enabled
        self._image_digest = image_digest
        self._hitl_ttl_seconds = hitl_ttl_seconds
        self._limits = limits
        self._redis = redis_client
        self._mcp_tool_call_repository = mcp_tool_call_repository
        self._attachment_gate = attachment_gate
        self._pending: dict[str, CodeExecutePendingPayload] = {}

    @traceable(name="code_execute.request")
    async def request_run(
        self,
        *,
        thread_id: str,
        owner_user_id: str,
        org_id: str | None,
        source_text: str,
        attachment_ids: tuple[str, ...] = (),
    ) -> HITLCardView:
        """Validate, stash pending (TTL = card TTL), mint mcp_tool_approval card."""
        payload = await self._prepare_pending(
            thread_id=thread_id,
            owner_user_id=owner_user_id,
            org_id=org_id,
            source_text=source_text,
            attachment_ids=attachment_ids,
        )
        return await self._mint_approval_card(payload)

    @traceable(name="code_execute.run_user_click")
    async def run_now(
        self,
        *,
        thread_id: str,
        owner_user_id: str,
        org_id: str | None,
        source_text: str,
        attachment_ids: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Run from the Run click itself — the click is the consent (ADR 0044).

        The user who pressed ``Запустить`` on a fence has already expressed the explicit
        intent a second card used to ask for, so no card is minted on this path. What the
        card supplied is kept: the same validation, pending TTL, owner/RLS gate,
        ``code_sha256`` binding, isolation limits, sanitized streams and idempotent
        result. The click is recorded in the audit chain before anything executes;
        ``execute_after_approval`` stays the single execution entry point.

        Fail-closed exception: when the deployment enforces MFA step-up for high-risk
        approve, the click is *not* enough — step-up is re-authentication, not a
        redundant confirmation — so the caller must use the card path
        (:class:`CodeExecuteStepUpRequiredError`).
        """
        if self._hitl.step_up_mandatory:
            raise CodeExecuteStepUpRequiredError
        payload = await self._prepare_pending(
            thread_id=thread_id,
            owner_user_id=owner_user_id,
            org_id=org_id,
            source_text=source_text,
            attachment_ids=attachment_ids,
        )
        await _audit_run_click(payload)
        logger.info(
            "code_execute.click_approved",
            task_id=payload.task_id,
            thread_id=payload.thread_id,
            code_sha256=payload.code_sha256,
            attachment_count=len(payload.attachment_ids),
        )
        return await self.execute_after_approval(task_id=payload.task_id)

    async def _prepare_pending(
        self,
        *,
        thread_id: str,
        owner_user_id: str,
        org_id: str | None,
        source_text: str,
        attachment_ids: tuple[str, ...],
    ) -> CodeExecutePendingPayload:
        """Validate the request and stash it under the HITL TTL (shared by both paths)."""
        if not self._enabled:
            msg = "code execute is disabled"
            raise PermissionError(msg)
        text = source_text.strip()
        if not text:
            msg = "source_text is required"
            raise ValueError(msg)
        if len(text.encode("utf-8")) > 200_000:
            msg = "source_text exceeds max size"
            raise ValueError(msg)
        ids = tuple(aid.strip() for aid in attachment_ids if aid.strip())
        if ids and self._attachment_gate is None:
            msg = "attachment_ids require an ownership gate"
            raise ValueError(msg)
        if self._attachment_gate is not None and ids:
            await self._attachment_gate.assert_owned(user_id=owner_user_id.strip(), attachment_ids=ids)

        digest = code_sha256(text)
        task_id = f"{CODE_EXEC_TASK_PREFIX}{uuid4().hex[:12]}"
        payload = CodeExecutePendingPayload(
            task_id=task_id,
            thread_id=thread_id.strip(),
            user_id=owner_user_id.strip(),
            org_id=(org_id or "").strip(),
            source_text=text,
            code_sha256=digest,
            attachment_ids=ids,
            limits=self._limits,
            image_digest=self._image_digest,
        )
        await self._store_pending(payload)
        logger.info(
            "code_execute.requested",
            task_id=task_id,
            thread_id=thread_id,
            code_sha256=digest,
            attachment_count=len(ids),
        )
        return payload

    async def _mint_approval_card(self, payload: CodeExecutePendingPayload) -> HITLCardView:
        """Card path (tool-call style consent): the approve click is what runs it."""
        files_preview = ",".join(payload.attachment_ids) if payload.attachment_ids else "(none)"
        preview = (
            f"code_sha256={payload.code_sha256[:16]}…; files=[{files_preview}]; "
            f"limits={self._limits.timeout_seconds}s/"
            f"{self._limits.memory_mb}MB; image={self._image_digest[:48]}"
        )
        text = payload.source_text
        card = await self._hitl.create_tool_approval_card(
            thread_id=payload.thread_id,
            task_id=payload.task_id,
            server_name=_PLATFORM_SERVER,
            tool_name=_TOOL,
            side_effect="write",
            risk_score=risk_score_for_tier("high"),
            argument_preview=f"{preview}\n---\n{text[:8000]}{'…' if len(text) > 8000 else ''}",
            owner_user_id=payload.user_id,
            org_id=payload.org_id,
            ttl_seconds=self._hitl_ttl_seconds,
        )
        logger.info(
            "code_execute.approval_card_minted",
            task_id=payload.task_id,
            thread_id=payload.thread_id,
            card_id=card.card_id,
            code_sha256=payload.code_sha256,
        )
        return card

    @traceable(name="code_execute.execute_after_approval")
    async def execute_after_approval(self, *, task_id: str) -> dict[str, object]:
        """Run sandbox only when pending hash still matches stashed source."""
        payload = await self._load_pending(task_id)
        if payload is None:
            msg = f"pending code execute missing for task_id={task_id}"
            raise ValueError(msg)

        if payload.result_json:
            cached = json.loads(payload.result_json)
            if isinstance(cached, dict):
                cached_outcome = str(cached.get("outcome", "ok"))
                if cached_outcome in CODE_EXECUTE_OUTCOMES:
                    agent_metrics.record_code_execute_outcome(cached_outcome)
                return cached

        if code_sha256(payload.source_text) != payload.code_sha256:
            agent_metrics.record_code_execute_outcome("denied")
            msg = "code hash mismatch; mint a new Run card"
            raise ValueError(msg)

        job_id = payload.fencing_job_id or f"job-{uuid4().hex[:16]}"
        await self._store_pending(payload.model_copy(update={"fencing_job_id": job_id}))

        mcp_outcome = await call_mcp_tool(
            MCPToolCallParams(
                server_name=_PLATFORM_SERVER,
                tool_name=_TOOL,
                arguments={
                    "user_id": payload.user_id,
                    "thread_id": payload.thread_id,
                    "source_text": payload.source_text,
                    "code_sha256": payload.code_sha256,
                    "image_digest": payload.image_digest,
                    "job_id": job_id,
                    "attachment_ids_json": json.dumps(list(payload.attachment_ids)),
                    "timeout_seconds": str(payload.limits.timeout_seconds),
                    "memory_mb": str(payload.limits.memory_mb),
                    "cpus": str(payload.limits.cpus),
                    "pids_limit": str(payload.limits.pids_limit),
                    "max_stdout_bytes": str(payload.limits.max_stdout_bytes),
                    "max_artifact_bytes": str(payload.limits.max_artifact_bytes),
                },
                actor_user_id=payload.user_id,
                actor_org_id=payload.org_id,
                actor_thread_id=payload.thread_id,
            ),
            self._mcp_registry,
            conversation_id=payload.thread_id,
            repository=self._mcp_tool_call_repository,
        )
        raw = _parse_mcp_json_payload(mcp_outcome.content)
        if mcp_outcome.is_error and (raw is None or "outcome" not in raw):
            agent_metrics.record_code_execute_outcome("error")
            msg = "code_execute MCP call failed"
            raise RuntimeError(msg)
        if raw is None:
            agent_metrics.record_code_execute_outcome("error")
            msg = "code_execute MCP returned unexpected payload"
            raise RuntimeError(msg)

        run_outcome = str(raw.get("outcome", "error"))
        if run_outcome not in CODE_EXECUTE_OUTCOMES:
            run_outcome = "error"
        duration_raw = raw.get("duration_ms", 0)
        duration_ms = int(duration_raw) if isinstance(duration_raw, (int, float, str)) else 0
        agent_metrics.record_code_execute_outcome(run_outcome)
        agent_metrics.observe_code_execute_duration_ms(duration_ms)

        stdout = sanitize_sandbox_stream(
            str(raw.get("stdout", "")),
            max_bytes=payload.limits.max_stdout_bytes,
        )
        stderr = sanitize_sandbox_stream(
            str(raw.get("stderr", "")),
            max_bytes=payload.limits.max_stdout_bytes,
        )
        fenced = fence_sandbox_output(stdout=stdout, stderr=stderr, job_id=job_id)
        exit_code = raw.get("exit_code")
        # Chat chrome uses summary_code + structured streams; fence stays off-chat (LLM/tool).
        detail = f" (exit {exit_code})" if isinstance(exit_code, int) else ""
        response: dict[str, object] = {
            "summary_code": "off_graph_code_execute_result",
            "summary_params": {"outcome": run_outcome, "detail": detail},
            "task_id": payload.task_id,
            "job_id": job_id,
            "outcome": run_outcome,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "code_sha256": payload.code_sha256,
            "image_digest": str(raw.get("image_digest") or payload.image_digest),
            "fenced_output": fenced,
            "stdout": stdout,
            "stderr": stderr,
            "denied_reason": str(raw.get("denied_reason") or ""),
            "attachment_ids": list(payload.attachment_ids),
        }
        await self._store_pending(
            payload.model_copy(
                update={
                    "fencing_job_id": job_id,
                    "result_json": json.dumps(response, ensure_ascii=False),
                }
            )
        )
        logger.info(
            "code_execute.finished",
            task_id=task_id,
            job_id=job_id,
            outcome=run_outcome,
            code_sha256=payload.code_sha256,
            duration_ms=duration_ms,
        )
        return response

    async def discard_pending(self, *, task_id: str) -> None:
        await self._delete_pending(task_id)

    async def _store_pending(self, payload: CodeExecutePendingPayload) -> None:
        self._pending[payload.task_id] = payload
        if self._redis is None:
            return
        key = f"{_PENDING_PREFIX}{payload.task_id}"
        await self._redis.set(
            key,
            payload.model_dump_json(),
            ex=self._hitl_ttl_seconds,
        )

    async def _load_pending(self, task_id: str) -> CodeExecutePendingPayload | None:
        if self._redis is not None:
            raw = await self._redis.get(f"{_PENDING_PREFIX}{task_id}")
            if raw:
                text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                loaded = CodeExecutePendingPayload.model_validate_json(text)
                self._pending[task_id] = loaded
                return loaded
        return self._pending.get(task_id)

    async def _delete_pending(self, task_id: str) -> None:
        self._pending.pop(task_id, None)
        if self._redis is not None:
            await self._redis.delete(f"{_PENDING_PREFIX}{task_id}")


async def _audit_run_click(payload: CodeExecutePendingPayload) -> None:
    """Record the consent a Run click carries, before anything executes (ADR 0045).

    Same rule as the card audit (020): the chain names the fact (who approved what
    code hash in which thread) and never the code or the files.
    """
    await get_audit_logger().append_async(
        timestamp=datetime.now(UTC).isoformat(),
        conversation_id=payload.thread_id,
        event="code_execute_user_click_approved",
        metadata={
            "task_id": payload.task_id,
            "code_sha256": payload.code_sha256,
            "user_id": payload.user_id,
            "org_id": payload.org_id,
            "attachment_count": str(len(payload.attachment_ids)),
            "approval_source": "user_run_click",
        },
    )


def _parse_mcp_json_payload(content: list[dict[str, object]]) -> dict[str, object] | None:
    """Extract the first text JSON object from an MCP content list."""
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None
