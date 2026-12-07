# mcp_servers/edms/edms_adapter/tools/free_register_document.py

"""Tool: free_register_document (write; Host HITL; irreversible; arbitrary reg num)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.auth import resolve_sed_actor_user_id
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import (
    STUB_FORBIDDEN_DOCUMENT_ID,
    STUB_MISSING_DOCUMENT_ID,
    truncate_text,
)
from mcp_servers.edms.edms_adapter.client.write_guard import (
    DOCUMENT_FREE_REGISTER_IDEMPOTENCY,
    document_free_register_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._process_resolve import resolve_employee_and_process_ids
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_DOCUMENT_ID_MAX_CHARS,
    EDMS_FILTER_BOOL_MAX_CHARS,
    EDMS_FILTER_DATE_MAX_CHARS,
    EDMS_FILTER_NAME_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
)


def _truthy(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "y"}


def _reg_number_from_document(raw: Any) -> str | None:
    if not isinstance(raw, dict):
        return None
    nested = raw.get("document")
    if isinstance(nested, dict):
        val = nested.get("regNumber") or nested.get("reg_number")
        if val is not None and str(val).strip():
            return str(val).strip()
    val = raw.get("regNumber") or raw.get("reg_number")
    if val is not None and str(val).strip():
        return str(val).strip()
    return None


def _trim_free_register_args(
    *,
    document_id: str,
    employee_id: str,
    process_id: str,
    reg_num: str,
    reg_date: str,
    journal_number: str,
    ignore_errors: str,
    use_reserve_reg_num: str,
    idempotency_key: str,
) -> tuple[str, str, str, str, str, str, bool, bool, str, str, dict[str, object]]:
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    emp_in = employee_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    proc_in = process_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    num = reg_num.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    reg = reg_date.strip()[:EDMS_FILTER_DATE_MAX_CHARS]
    journal = journal_number.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    ignore = _truthy(ignore_errors[:EDMS_FILTER_BOOL_MAX_CHARS])
    reserve = _truthy(use_reserve_reg_num[:EDMS_FILTER_BOOL_MAX_CHARS])
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {
        "document_id": doc_id,
        "ignore_errors": ignore,
        "use_reserve_reg_num": reserve,
    }
    if emp_in:
        params["employee_id"] = emp_in
    if proc_in:
        params["process_id"] = proc_in
    if num:
        params["reg_num"] = num
    if reg:
        params["reg_date"] = reg
    if journal:
        params["journal_number"] = journal
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor
    return doc_id, emp_in, proc_in, num, reg, journal, ignore, reserve, idem, actor, params


async def free_register_document(
    document_id: str,
    reg_num: str = "",
    reg_date: str = "",
    employee_id: str = "",
    process_id: str = "",
    journal_number: str = "",
    ignore_errors: str = "false",
    use_reserve_reg_num: str = "false",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Free-register one SED document with an explicit (or reserved) reg number."""
    cfg = config()
    (
        doc_id,
        emp_in,
        proc_in,
        num,
        reg,
        journal,
        ignore,
        reserve,
        idem,
        actor,
        params,
    ) = _trim_free_register_args(
        document_id=document_id,
        employee_id=employee_id,
        process_id=process_id,
        reg_num=reg_num,
        reg_date=reg_date,
        journal_number=journal_number,
        ignore_errors=ignore_errors,
        use_reserve_reg_num=use_reserve_reg_num,
        idempotency_key=idempotency_key,
    )
    audit_tool_call(tool="free_register_document", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")
    if not reserve and not num:
        raise ValueError("reg_num is required unless use_reserve_reg_num=true")
    if not reserve and not reg:
        raise ValueError("reg_date is required unless use_reserve_reg_num=true")

    try:
        if not cfg.live:
            result = _stub_free_register(document_id=doc_id)
            audit_tool_call(
                tool="free_register_document",
                principal="stub",
                params=params,
                outcome="stub_noop",
            )
            return result
        return await _live_free_register_fenced(
            cfg=cfg,
            doc_id=doc_id,
            emp_in=emp_in,
            proc_in=proc_in,
            num=num,
            reg=reg,
            journal=journal,
            ignore=ignore,
            reserve=reserve,
            idem=idem,
            actor=actor,
            params=params,
        )
    except EdmsClientError as exc:
        audit_tool_call(
            tool="free_register_document",
            principal="user",
            params=params,
            outcome=exc.code,
        )
        return as_tool_error(exc)


async def _live_free_register_fenced(
    *,
    cfg: EdmsAdapterConfig,
    doc_id: str,
    emp_in: str,
    proc_in: str,
    num: str,
    reg: str,
    journal: str,
    ignore: bool,
    reserve: bool,
    idem: str,
    actor: str,
    params: dict[str, object],
) -> dict[str, Any]:
    emp_id, proc_id = await resolve_employee_and_process_ids(
        cfg=cfg,
        document_id=doc_id,
        employee_id=emp_in,
        process_id=proc_in,
    )
    params["employee_id"] = emp_id
    params["process_id"] = proc_id
    key = document_free_register_idempotency_key(
        document_id=doc_id,
        process_id=proc_id,
        employee_id=emp_id,
        reg_num=num,
        use_reserve_reg_num=reserve,
        idempotency_key=idem,
        actor_user_id=actor,
    )

    async def _once() -> dict[str, Any]:
        return await _live_free_register(
            cfg=cfg,
            document_id=doc_id,
            employee_id=emp_id,
            process_id=proc_id,
            reg_num=num,
            reg_date=reg,
            journal_number=journal,
            ignore_errors=ignore,
            use_reserve_reg_num=reserve,
        )

    result = await DOCUMENT_FREE_REGISTER_IDEMPOTENCY.run(key, _once)
    outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
    audit_tool_call(
        tool="free_register_document",
        principal="user",
        params=params,
        outcome=str(outcome),
    )
    return result


def _stub_free_register(*, document_id: str) -> dict[str, Any]:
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
            hint="Need DOCUMENT_PROCESS_FREE_REGISTRATION on this card",
            status_code=403,
        )
    return {
        "stub": True,
        "tool": "free_register_document",
        "document_id": document_id,
        "status": "stub_noop",
        "effect_applied": False,
        "next_steps": ["get_document", "get_document_process_summary"],
    }


async def _live_free_register(
    *,
    cfg: EdmsAdapterConfig,
    document_id: str,
    employee_id: str,
    process_id: str,
    reg_num: str,
    reg_date: str,
    journal_number: str,
    ignore_errors: bool,
    use_reserve_reg_num: bool,
) -> dict[str, Any]:
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        docs = DocumentsClient(transport)
        status_code = await docs.free_register_document(
            bearer_token=token,
            document_id=document_id,
            process_id=process_id,
            employee_id=employee_id,
            reg_num=reg_num,
            reg_date=reg_date,
            journal_number=journal_number,
            ignore_errors=ignore_errors,
            use_reserve_reg_num=use_reserve_reg_num,
        )
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "free_register_document",
            "document_id": document_id,
            "process_id": process_id,
            "employee_id": employee_id,
            "status": "free_registered",
            "effect_applied": True,
            "http_status": status_code,
            "use_reserve_reg_num": use_reserve_reg_num,
            "next_steps": ["get_document", "get_document_process_summary"],
            "hydrate_hint": "Call get_document for reg_number/status after free registration.",
        }
        if reg_num:
            payload["reg_num_requested"] = truncate_text(reg_num, max_chars=cfg.title_max_chars)
        try:
            card = await docs.get_document(bearer_token=token, document_id=document_id)
            applied = _reg_number_from_document(card)
            if applied is not None:
                payload["reg_number"] = truncate_text(applied, max_chars=cfg.title_max_chars)
        except EdmsClientError:
            pass
        return payload
    finally:
        if owns_transport():
            await transport.aclose()
