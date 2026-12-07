# mcp_servers/edms/edms_adapter/tools/download_document_attachment.py

"""Tool: download_document_attachment — bytes + optional text/OCR extract."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.client.attachment_text import (
    clamp_download_bytes,
    extract_attachment_text,
    maybe_base64,
)
from mcp_servers.edms.edms_adapter.client.documents import DocumentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.filter_codec import parse_nonneg_int, parse_optional_bool
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_ATTACHMENT_ID_MAX_CHARS,
    EDMS_DOCUMENT_ID_MAX_CHARS,
)


async def download_document_attachment(
    document_id: str,
    attachment_id: str,
    extract_text: str = "true",
    force_ocr: str = "false",
    include_base64: str = "false",
    max_chars: str = "",
) -> dict[str, Any]:
    """Download one SED attachment; optionally extract text/OCR (no invented content)."""
    cfg = config()
    doc_id = document_id.strip()[:EDMS_DOCUMENT_ID_MAX_CHARS]
    att_id = attachment_id.strip()[:EDMS_ATTACHMENT_ID_MAX_CHARS]
    params: dict[str, object] = {
        "document_id": doc_id,
        "attachment_id": att_id,
        "extract_text": extract_text,
        "force_ocr": force_ocr,
        "include_base64": include_base64,
    }
    audit_tool_call(tool="download_document_attachment", principal="mcp", params=params, outcome="start")

    if not doc_id or "*" in doc_id or "?" in doc_id or not att_id or "*" in att_id or "?" in att_id:
        return as_tool_error(
            EdmsClientError(
                code="invalid_id",
                message="document_id and attachment_id must be exact ids",
                hint="Resolve ids via search_documents → list_document_attachments",
            )
        )

    do_extract = parse_optional_bool(extract_text, field_name="extract_text")
    if do_extract is None:
        do_extract = True
    do_ocr = parse_optional_bool(force_ocr, field_name="force_ocr") or False
    do_b64 = parse_optional_bool(include_base64, field_name="include_base64") or False
    max_text = parse_nonneg_int(max_chars, default=32_000, field_name="max_chars")

    if not cfg.live:
        return _stub(doc_id=doc_id, att_id=att_id, params=params, extract=do_extract)

    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw_bytes, content_type = await DocumentsClient(transport).download_attachment(
            bearer_token=token,
            document_id=doc_id,
            attachment_id=att_id,
        )
        data, bytes_truncated = clamp_download_bytes(raw_bytes)
        payload: dict[str, Any] = {
            "stub": False,
            "tool": "download_document_attachment",
            "document_id": doc_id,
            "attachment_id": att_id,
            "content_type": content_type,
            "size_bytes": len(raw_bytes),
            "bytes_truncated": bytes_truncated,
            "next_steps": ["list_document_attachments", "get_document"],
        }
        if do_extract:
            extracted = extract_attachment_text(
                data,
                content_type=content_type,
                force_ocr=do_ocr,
                max_chars=max_text,
            )
            payload["text"] = extracted.get("text", "")
            payload["text_truncated"] = extracted.get("truncated", False)
            payload["extraction_source"] = extracted.get("extraction_source")
            if extracted.get("hint"):
                payload["hint"] = extracted["hint"]
        b64 = maybe_base64(data, include=do_b64)
        if b64 is not None:
            payload["content_base64"] = b64
        elif do_b64:
            payload["hint"] = payload.get("hint") or "File too large for include_base64; text extract only or Host import"
        audit_tool_call(
            tool="download_document_attachment",
            principal="user",
            params=params,
            outcome="ok",
        )
        return payload
    except EdmsClientError as exc:
        audit_tool_call(
            tool="download_document_attachment",
            principal="user",
            params=params,
            outcome=exc.code,
        )
        return as_tool_error(exc)
    finally:
        if owns_transport():
            await transport.aclose()


def _stub(*, doc_id: str, att_id: str, params: dict[str, object], extract: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "stub": True,
        "tool": "download_document_attachment",
        "document_id": doc_id,
        "attachment_id": att_id,
        "content_type": "text/plain",
        "size_bytes": 12,
        "bytes_truncated": False,
        "next_steps": ["list_document_attachments", "get_document"],
    }
    if extract:
        payload["text"] = "stub attachment"
        payload["text_truncated"] = False
        payload["extraction_source"] = "text_decode"
    audit_tool_call(tool="download_document_attachment", principal="stub", params=params, outcome="ok")
    return payload
