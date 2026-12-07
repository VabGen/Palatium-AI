# src/palatium_ai/domain/mcp/hitl_idempotency.py

"""Inject HITL card_id into MCP write args as idempotency_key (Host → adapter)."""

from __future__ import annotations

from collections.abc import Mapping


def inject_hitl_idempotency_key(
    arguments: dict[str, object],
    *,
    resume: object,
    input_schema: Mapping[str, object] | None,
) -> None:
    """Fill empty ``idempotency_key`` from resume ``card_id`` when the tool schema accepts it.

    Mutates ``arguments`` in place. Never overwrites a non-empty caller key.
    No-op when resume lacks card_id or the tool has no ``idempotency_key`` property.
    """
    props = input_schema.get("properties") if isinstance(input_schema, Mapping) else None
    if not isinstance(props, Mapping) or "idempotency_key" not in props:
        return
    if not isinstance(resume, Mapping):
        return
    card_id = resume.get("card_id")
    if not isinstance(card_id, str):
        return
    key = card_id.strip()
    if not key:
        return
    existing = arguments.get("idempotency_key")
    if isinstance(existing, str) and existing.strip():
        return
    arguments["idempotency_key"] = key
