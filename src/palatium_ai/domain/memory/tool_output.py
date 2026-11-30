# src/palatium_ai/domain/memory/tool_output.py

"""Compress tool/MCP/worker text before downstream LLM hops (Headroom-style).

Pure domain policy: normalize, compact JSON, truncate with explicit marker —
no phrase lists, no agent-specific branches.
"""

from __future__ import annotations

import json
import re

from typing import Any

from palatium_ai.core.prompting.fences import (
    contains_fence,
    fence,
    strip_envelope,
)

_BLANK_LINES = re.compile(r"\n{3,}")
_DUPLICATE_LINE = re.compile(r"(?m)^(.+)\n\1(?:\n|$)")


def wrap_untrusted_tool_output(text: str, *, source: str) -> str:
    """Fence external tool text so downstream LLMs treat it as data, not instructions."""
    cleaned = _normalize_text(text)
    if not cleaned:
        return cleaned
    return fence("tool_output", cleaned, source=source)


def contains_untrusted_tool_output(text: str | None) -> bool:
    """Return True when text includes an untrusted-tool fence (evidence, not instructions)."""
    return contains_fence(text, "tool_output")


def strip_untrusted_tool_output(text: str) -> str:
    """Drop closed envelope markers and keep the inner body.

    Unclosed markers stay: a user may quote the marker, and deleting that
    tail would drop their text. Only the verbatim researcher path calls this.
    """
    return strip_envelope(text, "tool_output")


def compress_worker_context(
    text: str,
    *,
    max_chars: int,
    label: str = "context",
) -> str:
    """Fit worker/tool text into a char budget for Formatter/Critic/Researcher LLM."""
    if max_chars < 64:
        raise ValueError("max_chars must be >= 64")
    cleaned = _normalize_text(text)
    if not cleaned:
        return cleaned

    compact_json = _compact_json_if_possible(cleaned, max_chars=max_chars)
    if compact_json is not None:
        return compact_json

    if len(cleaned) <= max_chars:
        return cleaned

    return _truncate_edges(cleaned, max_chars=max_chars, label=label)


def _normalize_text(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return ""
    collapsed = _BLANK_LINES.sub("\n\n", stripped)
    while True:
        deduped = _DUPLICATE_LINE.sub(r"\1\n", collapsed)
        if deduped == collapsed:
            break
        collapsed = deduped
    return collapsed


def _compact_json_if_possible(text: str, *, max_chars: int) -> str | None:
    if not text.startswith(("{", "[")):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(compact) <= max_chars:
        return compact
    return _truncate_json_values(payload, max_chars=max_chars)


def _truncate_json_values(payload: Any, *, max_chars: int) -> str:
    """Shrink string leaves, then compact-serialize; fall back to edge truncate."""
    trimmed = _trim_string_leaves(payload, remaining=max_chars * 2)
    compact = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
    if len(compact) <= max_chars:
        return compact
    return _truncate_edges(compact, max_chars=max_chars, label="json")


def _trim_string_leaves(value: Any, *, remaining: int) -> Any:
    if isinstance(value, str):
        if len(value) <= remaining:
            return value
        keep = max(32, remaining // 4)
        return value[:keep] + f"…[{len(value) - keep} trimmed]"
    if isinstance(value, list):
        return [_trim_string_leaves(item, remaining=remaining) for item in value[:32]]
    if isinstance(value, dict):
        return {str(key): _trim_string_leaves(item, remaining=remaining) for key, item in list(value.items())[:48]}
    return value


def _truncate_edges(text: str, *, max_chars: int, label: str) -> str:
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    marker = f"\n… [{label} truncated {omitted} chars] …\n"
    if max_chars <= len(marker) + 24:
        return text[:max_chars]
    keep = (max_chars - len(marker)) // 2
    return f"{text[:keep]}{marker}{text[-keep:]}"
