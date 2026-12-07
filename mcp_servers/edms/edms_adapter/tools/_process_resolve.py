# mcp_servers/edms/edms_adapter/tools/_process_resolve.py

"""Resolve document process_id + employee_id from SED (never invent)."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.employees import EmployeesClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import summarize_current_user
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport


async def resolve_process_id(
    *,
    cfg: EdmsAdapterConfig,
    document_id: str,
    process_id: str,
) -> str:
    """Fill omitted process_id from ``GET api/document/{id}/process`` (never invent)."""
    proc_id = process_id.strip()
    if proc_id:
        return proc_id
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        process = await DocumentsClient(transport).get_document_process(
            bearer_token=token,
            document_id=document_id,
        )
        raw_id = process.get("id")
        if raw_id is None or not str(raw_id).strip():
            raise EdmsClientError(
                code="process_id_required",
                message="Document has no process id yet",
                hint="Ensure the card has a process; pass process_id explicitly",
            )
        return str(raw_id)
    finally:
        if owns_transport():
            await transport.aclose()


async def resolve_employee_and_process_ids(
    *,
    cfg: EdmsAdapterConfig,
    document_id: str,
    employee_id: str,
    process_id: str,
) -> tuple[str, str]:
    """Fill omitted employee/process from ``employee/me`` and ``GET …/process``."""
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        emp_id = employee_id.strip()
        if not emp_id:
            me = await EmployeesClient(transport).get_me(bearer_token=token)
            summarized = summarize_current_user(me, title_max_chars=cfg.title_max_chars)
            resolved = summarized.get("employee_id")
            if not resolved:
                raise EdmsClientError(
                    code="employee_id_required",
                    message="Could not resolve employee_id from api/employee/me",
                    hint="Pass employee_id from get_current_user; never invent",
                )
            emp_id = str(resolved)

        proc_id = process_id.strip()
        if not proc_id:
            process = await DocumentsClient(transport).get_document_process(
                bearer_token=token,
                document_id=document_id,
            )
            raw_id = process.get("id")
            if raw_id is None or not str(raw_id).strip():
                raise EdmsClientError(
                    code="process_id_required",
                    message="Document has no process id yet",
                    hint="Ensure the card has a process; pass process_id explicitly",
                )
            proc_id = str(raw_id)
        return emp_id, proc_id
    finally:
        if owns_transport():
            await transport.aclose()
