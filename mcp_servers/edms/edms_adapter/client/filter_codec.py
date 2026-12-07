# mcp_servers/edms/edms_adapter/client/filter_codec.py

"""Parse string-encoded MCP filter args into SED query/body values."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.models.document.filters_enums import DocumentFilterInclude
from mcp_servers.edms.edms_adapter.models.enums.document import DocCategory, DocumentStatus

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


def split_csv(raw: str) -> list[str]:
    """Split comma-separated tool arg; drop empties."""
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def parse_optional_bool(raw: str, *, field_name: str) -> bool | None:
    """Empty → None; true/false tokens → bool; else error."""
    text = (raw or "").strip().lower()
    if not text:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise EdmsClientError(
        code="invalid_bool_param",
        message=f"{field_name} must be true or false",
        hint=f"Pass {field_name}=true or {field_name}=false",
    )


def parse_nonneg_int(raw: str, *, default: int, field_name: str) -> int:
    """String page/size → int; empty uses default."""
    text = (raw or "").strip()
    if not text:
        return default
    if not text.isdigit():
        raise EdmsClientError(
            code="invalid_page_param",
            message=f"{field_name} must be a non-negative integer string",
            hint=f"Pass {field_name}=0 for the first page",
        )
    return int(text)


def parse_doc_categories(raw: str) -> list[str]:
    """Validate DocCategory tokens."""
    out: list[str] = []
    allowed = {item.value for item in DocCategory}
    for token in split_csv(raw):
        key = token.upper()
        if key not in allowed:
            raise EdmsClientError(
                code="invalid_category_constant",
                message=f"Unknown category_constants token: {token!r}",
                hint=f"Use one of: {', '.join(sorted(allowed))}",
            )
        out.append(key)
    return out


def parse_document_statuses(raw: str) -> list[str]:
    """Validate DocumentStatus tokens."""
    out: list[str] = []
    allowed = {item.value for item in DocumentStatus}
    for token in split_csv(raw):
        key = token.upper()
        if key not in allowed:
            raise EdmsClientError(
                code="invalid_document_status",
                message=f"Unknown status token: {token!r}",
                hint=f"Use SED DocumentStatus values such as {', '.join(sorted(list(allowed)[:8]))},…",
            )
        out.append(key)
    return out


def parse_int_ids(raw: str, *, field_name: str) -> list[int]:
    """Comma-separated integer ids (document_type_ids)."""
    out: list[int] = []
    for token in split_csv(raw):
        if not token.isdigit():
            raise EdmsClientError(
                code="invalid_int_id_list",
                message=f"{field_name} entries must be integers",
                hint="Take ids from search_directory hits",
            )
        out.append(int(token))
    return out


def parse_uuid_list(raw: str) -> list[str]:
    """Comma-separated UUID-like strings (pass-through after strip)."""
    return split_csv(raw)


def parse_document_includes(raw: str) -> list[str]:
    """Validate HTTP DocumentFilter.Include tokens for list expansion."""
    allowed = {item.value for item in DocumentFilterInclude}
    out: list[str] = []
    for token in split_csv(raw):
        key = token.upper()
        if key not in allowed:
            raise EdmsClientError(
                code="invalid_document_includes",
                message=f"Unknown includes token: {token!r}",
                hint=f"Use HTTP Include values: {', '.join(sorted(allowed))}",
            )
        out.append(key)
    return out


def append_query_value(params: dict[str, Any], key: str, value: object) -> None:
    """Set SED query key; lists stay lists for httpx repeated params."""
    if value is None:
        return
    if isinstance(value, str) and not value.strip():
        return
    if isinstance(value, list) and not value:
        return
    params[key] = value
