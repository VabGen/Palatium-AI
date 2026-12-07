# mcp_servers/edms/edms_adapter/tools/create_document.py

"""Tool: create_document (write draft РКК; Host HITL required)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.auth import resolve_sed_actor_user_id
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.client.write_guard import (
    DOCUMENT_CREATE_IDEMPOTENCY,
    document_create_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_DOCUMENT_ID_MAX_CHARS,
    EDMS_FILTER_NAME_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
    EDMS_QUERY_MAX_CHARS,
)

_STUB_FORBIDDEN_PROFILE = "00000000-0000-0000-0000-000000000403"
_STUB_MISSING_PROFILE = "00000000-0000-0000-0000-000000000404"


def _document_id_from_create_response(raw: dict[str, Any]) -> str | None:
    """Extract id from ``DocumentWithPermissions`` (``document.id``) or flat ``id``."""
    nested = raw.get("document")
    if isinstance(nested, dict):
        val = nested.get("id")
        if val is not None:
            return str(val)
    val = raw.get("id")
    if val is not None:
        return str(val)
    return None


def _trim_create_args(
    *,
    profile_id: str,
    short_summary: str,
    correspondent_id: str,
    correspondent_name: str,
    delivery_method_id: str,
    idempotency_key: str,
) -> tuple[str, str, str, str, str, str, str, dict[str, object]]:
    pid = profile_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    summary = short_summary.strip()[:EDMS_QUERY_MAX_CHARS]
    corr_id = correspondent_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    corr_name = correspondent_name.strip()[:EDMS_QUERY_MAX_CHARS]
    delivery = delivery_method_id.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {"profile_id": pid, "draft": True}
    if summary:
        params["short_summary"] = summary
    if corr_id:
        params["correspondent_id"] = corr_id
    if corr_name:
        params["correspondent_name"] = corr_name
    if delivery:
        params["delivery_method_id"] = delivery
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor
    return pid, summary, corr_id, corr_name, delivery, idem, actor, params


async def create_document(
    profile_id: str,
    short_summary: str = "",
    correspondent_id: str = "",
    correspondent_name: str = "",
    delivery_method_id: str = "",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Create one SED draft document (Host must HITL before call). Always draft."""
    cfg = config()
    pid, summary, corr_id, corr_name, delivery, idem, actor, params = _trim_create_args(
        profile_id=profile_id,
        short_summary=short_summary,
        correspondent_id=correspondent_id,
        correspondent_name=correspondent_name,
        delivery_method_id=delivery_method_id,
        idempotency_key=idempotency_key,
    )
    audit_tool_call(tool="create_document", principal="mcp", params=params, outcome="start")

    if not pid:
        raise ValueError("profile_id is required")

    key = document_create_idempotency_key(
        profile_id=pid,
        short_summary=summary,
        correspondent_id=corr_id,
        idempotency_key=idem,
        actor_user_id=actor,
    )

    async def _once() -> dict[str, Any]:
        if not cfg.live:
            return _stub_create(profile_id=pid, params=params)
        return await _live_create(
            cfg=cfg,
            profile_id=pid,
            short_summary=summary,
            correspondent_id=corr_id,
            correspondent_name=corr_name,
            delivery_method_id=delivery,
        )

    try:
        result = await DOCUMENT_CREATE_IDEMPOTENCY.run(key, _once)
        outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
        audit_tool_call(
            tool="create_document",
            principal="user" if cfg.live else "stub",
            params=params,
            outcome=str(outcome),
        )
        return result
    except EdmsClientError as exc:
        audit_tool_call(tool="create_document", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)


def _stub_create(*, profile_id: str, params: dict[str, object]) -> dict[str, Any]:
    """Stub write: never claim SED effect; deny sentinels return structured errors."""
    del params
    if profile_id == _STUB_MISSING_PROFILE:
        raise EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify profile_id from search_directory(doc_profile)",
            status_code=404,
        )
    if profile_id == _STUB_FORBIDDEN_PROFILE:
        raise EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Need CREATE_DOCUMENT authority in Канцлер",
            status_code=403,
        )
    return {
        "stub": True,
        "tool": "create_document",
        "profile_id": profile_id,
        "status": "stub_noop",
        "effect_applied": False,
        "draft": True,
        "next_steps": ["search_directory", "get_document", "create_correspondent"],
    }


async def _live_create(
    *,
    cfg: EdmsAdapterConfig,
    profile_id: str,
    short_summary: str,
    correspondent_id: str,
    correspondent_name: str,
    delivery_method_id: str,
) -> dict[str, Any]:
    """Live SED create; success only after 2xx + document id in body."""
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).create_document(
            bearer_token=token,
            profile_id=profile_id,
            short_summary=short_summary,
            correspondent_id=correspondent_id,
            correspondent_name=correspondent_name,
            delivery_method_id=delivery_method_id,
        )
        doc_id = _document_id_from_create_response(raw)
        if doc_id is None:
            raise EdmsClientError(
                code="sed_write_missing_id",
                message="SED create succeeded without document id",
                hint="Inspect SED DocumentWithPermissions; do not invent document_id",
            )
        nested = raw.get("document") if isinstance(raw.get("document"), dict) else raw
        summary_out = ""
        if isinstance(nested, dict):
            summary_out = str(nested.get("shortSummary") or nested.get("short_summary") or short_summary)
        return {
            "stub": False,
            "tool": "create_document",
            "document_id": doc_id,
            "profile_id": profile_id,
            "short_summary": truncate_text(summary_out, max_chars=cfg.title_max_chars),
            "status": "created",
            "effect_applied": True,
            "draft": True,
            "next_steps": ["get_document", "list_document_attachments", "search_documents"],
            "hydrate_hint": (
                "Draft only (registration/BPMN/attach are separate). "
                "Pass document_id into get_document; do not re-create the same profile+summary."
            ),
        }
    finally:
        if owns_transport():
            await transport.aclose()
