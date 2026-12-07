# mcp_servers/edms/edms_adapter/tools/archive_document.py

"""Tool: archive_document (write; Host HITL required)."""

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
    ARCHIVE_IDEMPOTENCY,
    archive_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_DOCUMENT_ID_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
)


async def archive_document(document_id: str, idempotency_key: str = "") -> dict[str, Any]:
    """Archive one EDMS document by exact id (Host must HITL before call)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {"document_id": doc_id}
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor
    audit_tool_call(tool="archive_document", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")

    key = archive_idempotency_key(
        document_id=doc_id,
        idempotency_key=idem,
        actor_user_id=actor,
    )

    async def _once() -> dict[str, Any]:
        if not cfg.live:
            return _stub_archive(doc_id=doc_id, params=params)
        return await _live_archive(cfg=cfg, doc_id=doc_id, params=params)

    try:
        result = await ARCHIVE_IDEMPOTENCY.run(key, _once)
        outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
        audit_tool_call(
            tool="archive_document",
            principal="user" if cfg.live else "stub",
            params=params,
            outcome=str(outcome),
        )
        return result
    except EdmsClientError as exc:
        audit_tool_call(tool="archive_document", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)


def _stub_archive(*, doc_id: str, params: dict[str, object]) -> dict[str, Any]:
    """Stub write: never claim SED effect; deny sentinels return structured errors."""
    if doc_id == STUB_MISSING_DOCUMENT_ID:
        raise EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify the id from a prior search/get",
            status_code=404,
        )
    if doc_id == STUB_FORBIDDEN_DOCUMENT_ID:
        raise EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Check document permissions in Канцлер",
            status_code=403,
        )
    # W3: stub must not pretend the document was archived in Канцлер.
    return {
        "stub": True,
        "tool": "archive_document",
        "document_id": doc_id,
        "status": "stub_noop",
        "effect_applied": False,
        "next_steps": ["get_document", "search_documents"],
    }


async def _live_archive(
    *,
    cfg: EdmsAdapterConfig,
    doc_id: str,
    params: dict[str, object],
) -> dict[str, Any]:
    """Live SED archive; success only after 2xx from transport."""
    del params  # audited by caller
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        status_code = await DocumentsClient(transport).archive_document(
            bearer_token=token,
            document_id=doc_id,
        )
        return {
            "stub": False,
            "tool": "archive_document",
            "document_id": doc_id,
            "status": "archived",
            "effect_applied": True,
            "http_status": status_code,
            "next_steps": ["get_document", "search_documents"],
        }
    finally:
        if owns_transport():
            await transport.aclose()
