# mcp_servers/edms/edms_adapter/tools/attach_document_file.py

"""Tool: attach_document_file (write; Host HITL required)."""

from __future__ import annotations

import base64
import hashlib
import re

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.auth import resolve_sed_actor_user_id
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.client.write_guard import (
    ATTACHMENT_UPLOAD_IDEMPOTENCY,
    attachment_upload_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_ATTACHMENT_CONTENT_BASE64_MAX_CHARS,
    EDMS_ATTACHMENT_DECODED_MAX_BYTES,
    EDMS_DOCUMENT_ID_MAX_CHARS,
    EDMS_FILTER_NAME_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
)

_STUB_FORBIDDEN_DOC = "__forbidden__"
_STUB_MISSING_DOC = "__missing__"
_SAFE_NAME = re.compile(r"^[^\\/]+$")


def _decode_content_base64(raw: str) -> bytes:
    """Decode base64 payload with hard size caps (fail-closed)."""
    text = raw.strip()
    if not text:
        raise EdmsClientError(
            code="attachment_content_required",
            message="content_base64 is required",
            hint="Pass the file bytes as standard base64",
        )
    # Encoded length upper bound ≈ 4/3 of decoded + padding.
    if len(text) > EDMS_ATTACHMENT_CONTENT_BASE64_MAX_CHARS:
        raise EdmsClientError(
            code="attachment_too_large",
            message="content_base64 exceeds adapter size cap",
            hint=f"Keep decoded size ≤ {EDMS_ATTACHMENT_DECODED_MAX_BYTES} bytes",
        )
    try:
        data = base64.b64decode(text, validate=True)
    except Exception as exc:
        raise EdmsClientError(
            code="attachment_base64_invalid",
            message="content_base64 is not valid base64",
            hint="Use standard base64 without data: URL prefix",
        ) from exc
    if len(data) > EDMS_ATTACHMENT_DECODED_MAX_BYTES:
        raise EdmsClientError(
            code="attachment_too_large",
            message="Decoded attachment exceeds adapter size cap",
            hint=f"Max {EDMS_ATTACHMENT_DECODED_MAX_BYTES} bytes for MCP attach in this slice",
        )
    if not data:
        raise EdmsClientError(
            code="attachment_content_empty",
            message="Decoded attachment is empty",
            hint="Pass a non-empty file",
        )
    return data


def _attachment_id_from_response(raw: dict[str, Any]) -> str | None:
    val = raw.get("id")
    if val is not None:
        return str(val)
    return None


async def attach_document_file(
    document_id: str,
    filename: str,
    content_base64: str,
    content_type: str = "application/octet-stream",
    additional: str = "",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Attach one file to a SED document (Host must HITL before call)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    name = filename.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    media = content_type.strip()[:EDMS_FILTER_NAME_MAX_CHARS] or "application/octet-stream"
    add_flag = additional.strip().lower() in {"1", "true", "yes", "additional"}
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {
        "document_id": doc_id,
        "filename": name,
        "content_chars": len(content_base64.strip()),
        "additional": add_flag,
    }
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor

    audit_tool_call(tool="attach_document_file", principal="mcp", params=params, outcome="start")
    if not doc_id:
        raise ValueError("document_id is required")
    if "*" in doc_id or "?" in doc_id:
        raise ValueError("document_id must be exact (no wildcards)")
    if not name or not _SAFE_NAME.match(name) or ".." in name:
        raise ValueError("filename must be a plain basename")

    try:
        content = _decode_content_base64(content_base64)
        digest = hashlib.sha256(content).hexdigest()[:16]
        params["content_sha16"] = digest

        key = attachment_upload_idempotency_key(
            document_id=doc_id,
            filename=name,
            content_sha16=digest,
            idempotency_key=idem,
            actor_user_id=actor,
        )

        async def _once() -> dict[str, Any]:
            if not cfg.live:
                return _stub_attach(document_id=doc_id, filename=name)
            return await _live_attach(
                cfg=cfg,
                document_id=doc_id,
                filename=name,
                content=content,
                content_type=media,
                additional=add_flag,
            )

        result = await ATTACHMENT_UPLOAD_IDEMPOTENCY.run(key, _once)
        outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
        audit_tool_call(
            tool="attach_document_file",
            principal="user" if cfg.live else "stub",
            params=params,
            outcome=str(outcome),
        )
        return result
    except EdmsClientError as exc:
        audit_tool_call(tool="attach_document_file", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)


def _stub_attach(*, document_id: str, filename: str) -> dict[str, Any]:
    if document_id == _STUB_MISSING_DOC:
        raise EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify document_id from create_document / get_document",
            status_code=404,
        )
    if document_id == _STUB_FORBIDDEN_DOC:
        raise EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Need DOCUMENT_UPDATE_ATTACHMENT on this card",
            status_code=403,
        )
    return {
        "stub": True,
        "tool": "attach_document_file",
        "document_id": document_id,
        "filename": filename,
        "status": "stub_noop",
        "effect_applied": False,
        "next_steps": ["list_document_attachments", "get_document"],
    }


async def _live_attach(
    *,
    cfg: EdmsAdapterConfig,
    document_id: str,
    filename: str,
    content: bytes,
    content_type: str,
    additional: bool,
) -> dict[str, Any]:
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await DocumentsClient(transport).upload_attachment(
            bearer_token=token,
            document_id=document_id,
            filename=filename,
            content=content,
            content_type=content_type,
            additional=additional,
        )
        att_id = _attachment_id_from_response(raw)
        if att_id is None:
            raise EdmsClientError(
                code="sed_write_missing_id",
                message="SED attach succeeded without attachment id",
                hint="Inspect AttachmentDocumentDto; do not invent attachment_id",
            )
        att_name = str(raw.get("originalName") or raw.get("name") or filename)
        return {
            "stub": False,
            "tool": "attach_document_file",
            "document_id": document_id,
            "attachment_id": att_id,
            "filename": truncate_text(att_name, max_chars=cfg.title_max_chars),
            "status": "attached",
            "effect_applied": True,
            "next_steps": ["list_document_attachments", "get_document", "download_document_attachment"],
            "hydrate_hint": "Pass attachment_id into list/download; do not re-upload the same bytes.",
        }
    finally:
        if owns_transport():
            await transport.aclose()
