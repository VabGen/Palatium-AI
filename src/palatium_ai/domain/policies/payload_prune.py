# src/palatium_ai/domain/policies/payload_prune.py

"""Drop payload entries that lost all their content after a text rewrite.

Two user-facing boundary policies rewrite strings in a dumped ``ContentDocument``:
``InternalVocabularyPolicy`` (our own notation) and ``LinkSafetyPolicy`` (links and
images). Either rewrite can leave an entry with nothing to show, and the contract
forbids empty text (``min_length=1``), so the entry itself has to go — padding it with
whitespace would fake content (050). The prune rule is identical for both, so it lives
here once instead of being copied per policy (055).
"""

from __future__ import annotations

from typing import Any

#: In-place marker set by a walker and consumed by :func:`prune_payload`.
DROP_KEY = "__palatium_drop__"
#: Identity of "this node is gone" (``None`` is a legitimate payload value).
DROPPED: object = object()
#: Typed blocks whose entries the contract requires (``min_length=1``): a container
#: that lost every entry has no shape left and must not reach the validator.
CONTAINER_FIELDS: tuple[str, ...] = ("blocks", "items", "rows", "series", "labels", "columns")


def prune_payload(node: object) -> object:
    """Rebuild a sanitized payload without entries marked :data:`DROP_KEY`.

    A block or item whose text was only a page address (or a stripped URL) has nothing
    left to show; the entry is removed instead of being padded. A container left with no
    entries goes with them.
    """
    if isinstance(node, dict):
        if node.get(DROP_KEY):
            return DROPPED
        pruned: dict[str, Any] = {}
        for key, value in node.items():
            if key == DROP_KEY:
                continue
            child = prune_payload(value)
            if child is not DROPPED:
                pruned[key] = child
        if "type" in pruned and any(not pruned.get(field) for field in CONTAINER_FIELDS if field in pruned):
            return DROPPED
        return pruned
    if isinstance(node, list):
        return [child for child in map(prune_payload, node) if child is not DROPPED]
    return node


__all__ = ["CONTAINER_FIELDS", "DROPPED", "DROP_KEY", "prune_payload"]
