# mcp_servers/edms/edms_adapter/client/document_filter_json.py

"""Parse full DocumentFilter JSON (camelCase) into SED query params."""

from __future__ import annotations

import json

from typing import Any

from pydantic import ValidationError
from pydantic.alias_generators import to_camel

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.models.document.document_filter import DocumentFilter

# Allowlist = snake_case model fields + camelCase HTTP DocumentFilter names.
_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        *(DocumentFilter.model_fields.keys()),
        *(to_camel(name) for name in DocumentFilter.model_fields),
    }
)

_MAX_FILTER_JSON_CHARS = 8000


def parse_filter_json(raw: str) -> dict[str, Any]:
    """Validate ``filter_json`` object and return camelCase query mapping."""
    text = (raw or "").strip()
    if not text:
        return {}
    if len(text) > _MAX_FILTER_JSON_CHARS:
        raise EdmsClientError(
            code="filter_json_too_large",
            message=f"filter_json exceeds {_MAX_FILTER_JSON_CHARS} chars",
            hint="Pass only DocumentFilter fields needed for the query",
        )
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EdmsClientError(
            code="filter_json_invalid",
            message="filter_json must be a JSON object",
            hint=str(exc),
        ) from exc
    if not isinstance(data, dict):
        raise EdmsClientError(
            code="filter_json_invalid",
            message="filter_json must be a JSON object",
            hint='Example: {"regNumber":"123","categoryConstants":["INCOMING"]}',
        )
    unknown = sorted(str(key) for key in data if str(key) not in _ALLOWED_KEYS)
    if unknown:
        raise EdmsClientError(
            code="filter_json_unknown_keys",
            message=f"Unknown DocumentFilter keys: {', '.join(unknown[:12])}",
            hint="Use camelCase DocumentFilter fields from Канцлер (regNumber, categoryConstants, …)",
        )
    try:
        model = DocumentFilter.model_validate(data)
    except ValidationError as exc:
        raise EdmsClientError(
            code="filter_json_validation_failed",
            message="filter_json failed DocumentFilter validation",
            hint=str(exc.errors()[:3]),
        ) from exc
    dumped = model.model_dump(by_alias=True, exclude_unset=True, mode="json")
    return {key: value for key, value in dumped.items() if value is not None}


def merge_document_query_params(
    *,
    base: dict[str, Any],
    filter_json_params: dict[str, Any],
) -> dict[str, Any]:
    """Merge curated params with filter_json (curated wins on key clash)."""
    out = dict(filter_json_params)
    out.update(base)
    return out
