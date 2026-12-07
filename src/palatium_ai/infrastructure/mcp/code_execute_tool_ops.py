# src/palatium_ai/infrastructure/mcp/code_execute_tool_ops.py

"""MCP op for ``platform.code_execute`` — delegates to sandbox runner (ADR 0029)."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteLimits
from palatium_ai.domain.mcp.models import MCPToolResult

if TYPE_CHECKING:
    from palatium_ai.domain.code_execute.ports import CodeSandboxRunnerPort
    from palatium_ai.domain.code_execute.staging import AttachmentStagingPort


async def code_execute(
    runner: CodeSandboxRunnerPort | None,
    arguments: dict[str, object],
    *,
    attachment_stager: AttachmentStagingPort | None = None,
) -> MCPToolResult:
    """Execute sandboxed Python after HITL path has verified the pending claim."""
    if runner is None:
        return _error_result("code_execute unavailable: sandbox runner not configured")

    parsed = _parse_job_args(arguments)
    if isinstance(parsed, MCPToolResult):
        return parsed
    source, digest, image, job_id, user_id, limits, attachment_ids = parsed

    input_files: tuple[tuple[str, str], ...] = ()
    staged = False
    try:
        staged_or_err = await _stage_inputs(
            attachment_stager,
            user_id=user_id,
            attachment_ids=attachment_ids,
            job_id=job_id,
            max_total_bytes=limits.max_artifact_bytes,
        )
        if isinstance(staged_or_err, MCPToolResult):
            return staged_or_err
        input_files = staged_or_err
        staged = bool(attachment_ids)

        job = CodeExecuteJob(
            job_id=job_id,
            code_sha256=digest,
            source_text=source,
            image_digest=image,
            limits=limits,
            input_files=input_files,
        )
        result = await runner.run(job)
        payload = {
            "tool": "code_execute",
            "job_id": result.job_id,
            "outcome": result.outcome,
            "exit_code": result.exit_code,
            "duration_ms": result.duration_ms,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "image_digest": result.image_digest or image,
            "denied_reason": result.denied_reason,
            "artifacts": [a.model_dump() for a in result.artifacts],
            "attachment_ids": list(attachment_ids),
        }
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            is_error=result.outcome in {"denied", "error"},
        )
    finally:
        if staged and attachment_stager is not None:
            await attachment_stager.cleanup(job_id=job_id)


def _parse_job_args(
    arguments: dict[str, object],
) -> tuple[str, str, str, str, str, CodeExecuteLimits, tuple[str, ...]] | MCPToolResult:
    source = _str(arguments.get("source_text"))
    digest = _str(arguments.get("code_sha256"))
    image = _str(arguments.get("image_digest"))
    job_id = _str(arguments.get("job_id"))
    user_id = _str(arguments.get("user_id"))
    if not source or not digest or not image or not job_id:
        return _error_result("Invalid params: source_text, code_sha256, image_digest, job_id required")
    if code_sha256(source) != digest:
        return _error_result("code hash mismatch")
    try:
        limits = CodeExecuteLimits(
            timeout_seconds=int(_str(arguments.get("timeout_seconds"), "10")),
            memory_mb=int(_str(arguments.get("memory_mb"), "512")),
            cpus=float(_str(arguments.get("cpus"), "1.0")),
            pids_limit=int(_str(arguments.get("pids_limit"), "64")),
            max_stdout_bytes=int(_str(arguments.get("max_stdout_bytes"), "65536")),
            max_artifact_bytes=int(_str(arguments.get("max_artifact_bytes"), "2097152")),
        )
    except (TypeError, ValueError) as exc:
        return _error_result(f"Invalid params: limits ({exc})")
    try:
        attachment_ids = _parse_attachment_ids(arguments.get("attachment_ids_json"))
    except ValueError as exc:
        return _error_result(str(exc))
    return source, digest, image, job_id, user_id, limits, attachment_ids


async def _stage_inputs(
    stager: AttachmentStagingPort | None,
    *,
    user_id: str,
    attachment_ids: tuple[str, ...],
    job_id: str,
    max_total_bytes: int,
) -> tuple[tuple[str, str], ...] | MCPToolResult:
    if not attachment_ids:
        return ()
    if stager is None:
        return _error_result("attachment_ids require a staging gate")
    if not user_id:
        return _error_result("user_id required when attachment_ids present")
    try:
        return await stager.stage_inputs(
            user_id=user_id,
            attachment_ids=attachment_ids,
            job_id=job_id,
            max_total_bytes=max_total_bytes,
        )
    except ValueError as exc:
        return _error_result(str(exc))


def _parse_attachment_ids(raw: object) -> tuple[str, ...]:
    text = _str(raw, "[]") or "[]"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        msg = "Invalid params: attachment_ids_json"
        raise ValueError(msg) from exc
    if not isinstance(parsed, list):
        msg = "Invalid params: attachment_ids_json must be a JSON array"
        raise ValueError(msg)
    out: list[str] = []
    for item in parsed:
        if not isinstance(item, str) or not item.strip():
            msg = "Invalid params: attachment ids must be non-empty strings"
            raise ValueError(msg)
        out.append(item.strip())
    return tuple(out)


def _str(value: object, default: str = "") -> str:
    if isinstance(value, str):
        return value.strip()
    if value is None:
        return default
    return str(value).strip() or default


def _error_result(message: str) -> MCPToolResult:
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps({"error": message}, ensure_ascii=False)}],
        is_error=True,
    )
