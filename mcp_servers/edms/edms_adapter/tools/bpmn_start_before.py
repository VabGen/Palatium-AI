# mcp_servers/edms/edms_adapter/tools/bpmn_start_before.py

"""Tool: bpmn_start_before (write; Host HITL; irreversible; process move)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.auth import resolve_sed_actor_user_id
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_FORBIDDEN_DOCUMENT_ID,
    STUB_MISSING_DOCUMENT_ID,
)
from mcp_servers.edms.edms_adapter.client.write_guard import (
    BPMN_START_BEFORE_IDEMPOTENCY,
    bpmn_start_before_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._process_resolve import resolve_process_id
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_BPMN_ACTIVITY_ID_MAX_CHARS,
    EDMS_DOCUMENT_ID_MAX_CHARS,
    EDMS_FILTER_LIST_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
)


def _parse_employee_ids(raw: str) -> list[str]:
    if not raw.strip():
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _trim_args(
    *,
    document_id: str,
    activity_id: str,
    process_id: str,
    employee_ids: str,
    idempotency_key: str,
) -> tuple[str, str, str, str, str, str, dict[str, object]]:
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    act_id = activity_id.strip()[:EDMS_BPMN_ACTIVITY_ID_MAX_CHARS]
    proc_in = process_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    emps_raw = employee_ids.strip()[:EDMS_FILTER_LIST_MAX_CHARS]
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {"document_id": doc_id, "activity_id": act_id}
    if proc_in:
        params["process_id"] = proc_in
    if emps_raw:
        params["employee_ids"] = emps_raw
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor
    return doc_id, act_id, proc_in, emps_raw, idem, actor, params


async def bpmn_start_before(
    document_id: str,
    activity_id: str,
    process_id: str = "",
    employee_ids: str = "",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Move SED process to start before a BPMN activity (Host must HITL before call)."""
    cfg = config()
    doc_id, act_id, proc_in, emps_raw, idem, actor, params = _trim_args(
        document_id=document_id,
        activity_id=activity_id,
        process_id=process_id,
        employee_ids=employee_ids,
        idempotency_key=idempotency_key,
    )
    audit_tool_call(tool="bpmn_start_before", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")
    if not act_id:
        raise ValueError("activity_id is required")
    if "*" in act_id or "?" in act_id:
        raise ValueError("activity_id must be exact (no wildcards)")

    try:
        if not cfg.live:
            result = _stub_start_before(document_id=doc_id)
            audit_tool_call(tool="bpmn_start_before", principal="stub", params=params, outcome="stub_noop")
            return result
        return await _live_start_before_fenced(
            cfg=cfg,
            doc_id=doc_id,
            act_id=act_id,
            proc_in=proc_in,
            emps_raw=emps_raw,
            idem=idem,
            actor=actor,
            params=params,
        )
    except EdmsClientError as exc:
        audit_tool_call(tool="bpmn_start_before", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)


async def _live_start_before_fenced(
    *,
    cfg: EdmsAdapterConfig,
    doc_id: str,
    act_id: str,
    proc_in: str,
    emps_raw: str,
    idem: str,
    actor: str,
    params: dict[str, object],
) -> dict[str, Any]:
    proc_id = await resolve_process_id(cfg=cfg, document_id=doc_id, process_id=proc_in)
    params["process_id"] = proc_id
    emps = _parse_employee_ids(emps_raw)
    key = bpmn_start_before_idempotency_key(
        document_id=doc_id,
        process_id=proc_id,
        activity_id=act_id,
        employee_ids=emps_raw,
        idempotency_key=idem,
        actor_user_id=actor,
    )

    async def _once() -> dict[str, Any]:
        return await _live_start_before(
            cfg=cfg,
            document_id=doc_id,
            process_id=proc_id,
            activity_id=act_id,
            employee_ids=emps,
        )

    result = await BPMN_START_BEFORE_IDEMPOTENCY.run(key, _once)
    outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
    audit_tool_call(tool="bpmn_start_before", principal="user", params=params, outcome=str(outcome))
    return result


def _stub_start_before(*, document_id: str) -> dict[str, Any]:
    if document_id == STUB_MISSING_DOCUMENT_ID:
        raise EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify document_id from create_document / get_document",
            status_code=404,
        )
    if document_id == STUB_FORBIDDEN_DOCUMENT_ID:
        raise EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Need DOCUMENT_PROCESS_MOVE on this card",
            status_code=403,
        )
    return {
        "stub": True,
        "tool": "bpmn_start_before",
        "document_id": document_id,
        "status": "stub_noop",
        "effect_applied": False,
        "next_steps": ["get_document_process_summary", "get_document"],
    }


async def _live_start_before(
    *,
    cfg: EdmsAdapterConfig,
    document_id: str,
    process_id: str,
    activity_id: str,
    employee_ids: list[str],
) -> dict[str, Any]:
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        docs = DocumentsClient(transport)
        status_code = await docs.bpmn_start_before(
            bearer_token=token,
            document_id=document_id,
            process_id=process_id,
            activity_id=activity_id,
            employee_ids=employee_ids,
        )
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "bpmn_start_before",
            "document_id": document_id,
            "process_id": process_id,
            "activity_id": activity_id,
            "status": "bpmn_started_before",
            "effect_applied": True,
            "http_status": status_code,
            "next_steps": ["get_document_process_summary", "get_document"],
            "hydrate_hint": "Call get_document_process_summary after process move.",
        }
        if employee_ids:
            payload["employee_ids"] = employee_ids
        return payload
    finally:
        if owns_transport():
            await transport.aclose()
