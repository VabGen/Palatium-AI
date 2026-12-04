# src/palatium_ai/core/observability/turn_trace.py

"""Compact per-turn trace for OTel / structlog / audit (ADR 0033).

Never logs bearer, refreshToken, secrets, or raw user text — only hashes/lengths.
Emission is fail-soft: Langfuse/OTel down → structlog fallback; never raises.
"""

from __future__ import annotations

import contextlib
import hashlib
import re

from typing import Any, Final, Literal

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.hop_timings import get_hop_collector
from palatium_ai.core.observability.redaction import hash8, redact
from palatium_ai.core.observability.turn_tokens import get_turn_token_collector
from palatium_ai.core.observability.turn_tool_ledger import recorded_turn_tools

logger = get_logger(__name__)

TurnStopReason = Literal["goal_reached", "budget", "needs_user", "refusal"]

EVENT_NAME: Final[str] = "agent.turn.trace"

_SECRET_MARKERS: Final[tuple[str, ...]] = (
    "bearer",
    "refreshtoken",
    "refresh_token",
    "authorization",
    "password",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "sedtoken",
    "sed_token",
)

_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(sk|pk|ghp|gho|AKIA|xox[baprs])[-_][A-Za-z0-9_-]{8,}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
)

# Header / assignment forms that would otherwise leave the marker word itself in the blob.
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(authorization|bearer|refresh[_-]?token|access[_-]?token|api[_-]?key|sed[_-]?token)"
    r"\s*[:=]\s*(?:bearer\s+)?\S+"
)
_BEARER_PREFIX_RE = re.compile(r"(?i)\bbearer\s+\S+")


def user_text_fingerprint(text: str | None) -> dict[str, object]:
    """Hash + length only — never the raw ask."""
    raw = text or ""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return {"user_text_sha256_16": digest, "user_text_chars": len(raw), "user_text_hash8": hash8(raw)}


def _scrub_string(text: str) -> str:
    scrubbed = redact(text) or ""
    scrubbed = _SECRET_ASSIGN_RE.sub("<redacted>", scrubbed)
    scrubbed = _BEARER_PREFIX_RE.sub("<redacted>", scrubbed)
    return _SECRET_VALUE_RE.sub("<token>", scrubbed)


def _scrub_value(value: object) -> object:
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, dict):
        return {str(k): _scrub_value(v) for k, v in value.items() if not _key_forbidden(str(k))}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item) for item in value]
    return value


def _key_forbidden(key: str) -> bool:
    folded = key.casefold().replace("-", "_")
    return any(marker in folded for marker in _SECRET_MARKERS)


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return default


def resolve_stop_reason(
    *,
    budget_exhausted: bool,
    refusal_reason: str | None,
    needs_user: bool,
) -> TurnStopReason:
    if budget_exhausted:
        return "budget"
    if (refusal_reason or "").strip():
        return "refusal"
    if needs_user:
        return "needs_user"
    return "goal_reached"


def resolve_topic_verdict(*, goal_topic_retries: int, answer_path: str | None) -> str:
    path = (answer_path or "").strip()
    if path == "goal_topic_honest":
        return "miss_exhausted"
    if goal_topic_retries > 0:
        return "revised"
    return "held_or_n_a"


def build_turn_trace(
    *,
    stop_reason: TurnStopReason,
    refusal_ftl_key: str | None = None,
    topic_verdict: str = "held_or_n_a",
    user_text: str | None = None,
    tools: list[dict[str, str]] | None = None,
    hop_count: int | None = None,
    token_prompt: int | None = None,
    token_completion: int | None = None,
    token_total: int | None = None,
    llm_calls: int | None = None,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    """Closed field set for one turn. Callers must not pass secrets or raw user text."""
    recorded_tools = tools if tools is not None else recorded_turn_tools()
    hops = get_hop_collector()
    tokens = get_turn_token_collector()
    prompt = token_prompt
    completion = token_completion
    total = token_total
    calls = llm_calls
    if tokens is not None:
        fields = tokens.as_log_fields()
        if prompt is None:
            prompt = _as_int(fields.get("token_prompt_total"))
        if completion is None:
            completion = _as_int(fields.get("token_completion_total"))
        if total is None:
            total = _as_int(fields.get("token_total"))
        if calls is None:
            calls = _as_int(fields.get("llm_calls"))
    payload: dict[str, object] = {
        "stop_reason": stop_reason,
        "refusal_ftl_key": (refusal_ftl_key or "").strip() or None,
        "tools": recorded_tools,
        "tool_hops": len(recorded_tools),
        "graph_hop_count": hop_count if hop_count is not None else (len(hops.hops) if hops else 0),
        "topic_verdict": topic_verdict,
        "token_prompt": prompt or 0,
        "token_completion": completion or 0,
        "token_total": total or 0,
        "llm_calls": calls or 0,
        **user_text_fingerprint(user_text),
    }
    if extra:
        for key, value in extra.items():
            if _key_forbidden(str(key)):
                continue
            payload[str(key)] = value
    scrubbed = _scrub_value(payload)
    if not isinstance(scrubbed, dict):
        return {}
    return scrubbed


def emit_turn_trace(payload: dict[str, object], *, thread_id: str = "", turn_id: str = "") -> None:
    """Dual-write: structlog always; OTel attributes when a span exists. Never raises."""
    safe = _scrub_value(payload)
    if not isinstance(safe, dict):
        return
    with contextlib.suppress(Exception):
        logger.info(EVENT_NAME, thread_id=thread_id or None, turn_id=turn_id or None, **safe)
    try:
        _attach_otel_attributes(safe)
    except Exception:  # noqa: BLE001 — Langfuse/collector down must not fail the turn
        logger.debug("agent.turn.trace.otel_skipped")


def _attach_otel_attributes(payload: dict[str, object]) -> None:
    from palatium_ai.core.observability.otel import get_tracer

    tracer = get_tracer()
    if tracer is None:
        return
    from opentelemetry import trace

    span = trace.get_current_span()
    if span is None or not span.is_recording():
        return
    for key, value in payload.items():
        attr = f"palatium.turn.{key}"
        if value is None:
            continue
        if isinstance(value, (bool, int, float, str)):
            span.set_attribute(attr, value)
        elif isinstance(value, list):
            # Compact tool chain — names only on the span; full list stays in structlog.
            if key == "tools":
                names = [str(item.get("name") or "") for item in value if isinstance(item, dict) and item.get("name")]
                span.set_attribute(attr, ",".join(names)[:512])
            else:
                span.set_attribute(attr, str(value)[:512])


def payload_contains_secret_marker(payload: dict[str, Any], *, markers: tuple[str, ...]) -> bool:
    """Test helper: True when any marker string appears in scrubbed payload values."""
    blob = str(_scrub_value(payload)).casefold()
    return any(marker.casefold() in blob for marker in markers)


__all__ = [
    "EVENT_NAME",
    "TurnStopReason",
    "build_turn_trace",
    "emit_turn_trace",
    "payload_contains_secret_marker",
    "resolve_stop_reason",
    "resolve_topic_verdict",
    "user_text_fingerprint",
]
