# mcp_servers/edms/edms_adapter/audit.py

"""Structured audit of tool calls — fail-closed param whitelist (020/W7)."""

from __future__ import annotations

import logging

from collections.abc import Mapping

_LOG = logging.getLogger("palatium.mcp.edms.audit")

# Only these keys may appear in audit params. Tokens / free text bodies never do.
_AUDIT_PARAM_ALLOW: frozenset[str] = frozenset(
    {
        "document_id",
        "employee_id",
        "attachment_id",
        "directory_id",
        "category",
        "doc_in_archive",
        "idempotency_key",
        "actor_user_id",
        "page",
        "size",
        "query_chars",
        "query_sha16",
        "filter_field_count",
        "filter_json_chars",
        "extract_text",
        "force_ocr",
        "include_base64",
    }
)
_QUERY_KEYS = frozenset(
    {
        "query",
        "search",
        "q",
        "reg_number",
        "out_reg_number",
        "short_summary",
        "author_last_name",
        "author_first_name",
        "author_middle_name",
        "correspondent_name",
        "recipient_name",
        "first_name",
        "last_name",
        "middle_name",
    }
)


def audit_safe_params(params: Mapping[str, object]) -> dict[str, object]:
    """Whitelist + fingerprint query text (never log raw query / bearer)."""
    safe: dict[str, object] = {}
    query_blob_parts: list[str] = []
    filter_field_count = 0
    for key, value in params.items():
        if key in _QUERY_KEYS and isinstance(value, str):
            text = value.strip()
            if text:
                query_blob_parts.append(text)
                filter_field_count += 1
            continue
        if key not in _AUDIT_PARAM_ALLOW:
            if isinstance(value, str) and value.strip():
                filter_field_count += 1
            continue
        if isinstance(value, str) and len(value) > 128:
            safe[key] = value[:128] + "…"
        else:
            safe[key] = value
    if query_blob_parts:
        blob = "|".join(query_blob_parts)
        safe["query_chars"] = len(blob)
        safe["query_sha16"] = _sha16(blob)
    if filter_field_count:
        safe["filter_field_count"] = filter_field_count
    return safe


def audit_tool_call(
    *,
    tool: str,
    principal: str,
    params: Mapping[str, object],
    outcome: str,
) -> None:
    """Emit one audit line (tool + principal + safe params + outcome)."""
    _LOG.info(
        "edms_mcp_tool tool=%s principal=%s outcome=%s params=%s",
        tool,
        principal or "anonymous",
        outcome,
        audit_safe_params(params),
    )


def _sha16(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
