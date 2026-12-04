# src/palatium_ai/application/services/memory_write_service.py

"""Gated medium-term memory writes (060 Write / Wave M4).

EXCEPTION (020 interactive HITL): system paths (context compaction, sleep-time
extract helpers) call this without an interactive card. Every write still runs
secret scan + PII classify + audit. User-initiated ``save_memory`` remains
HITL-gated via ``MemorySaveService``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from palatium_ai.application.services.pii_gate import classify_for_write
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text
from palatium_ai.domain.memory.namespaces import org_namespace, thread_namespace, user_namespace
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, ProfileSlot, profile_entry_key
from palatium_ai.domain.memory.types import (
    MEMORY_ORIGIN_KEY,
    MEMORY_TRUST_KEY,
    MemoryOrigin,
    MemoryTrust,
    MemoryType,
)

if TYPE_CHECKING:
    from palatium_ai.domain.memory.ports import MemoryPort

logger = get_logger(__name__)

NamespaceKind = Literal["thread", "user", "org"]
_CANONICAL_TYPES: frozenset[str] = frozenset({"preference", "fact", "incident", "episode"})


class MemoryWriteService:
    """Single gated put path for system memory writes (scan → PII → put → audit)."""

    def __init__(self, memory_port: MemoryPort) -> None:
        self._memory = memory_port

    async def put_system(
        self,
        *,
        namespace_kind: NamespaceKind,
        scope_id: str,
        entry_key: str,
        text: str,
        source: str,
        thread_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
        kind: str = "fact",
        confidence: float = 1.0,
        scan_field: str = "memory_system_write",
        profile_slot: ProfileSlot | None = None,
        slot_value: str = "",
        trust: MemoryTrust = "inferred",
    ) -> bool:
        """Persist one medium entry after gates; False on reject/empty (fail-closed on secrets)."""
        text_value = text.strip()
        if not text_value or not entry_key.strip() or not scope_id.strip():
            return False
        try:
            scan_text(text_value, field=scan_field)
        except SecretScanError:
            logger.warning(
                "memory_write.secret_blocked",
                source=source,
                thread_id=thread_id,
                entry_key=entry_key.strip()[:128],
            )
            return False

        namespace = _resolve_namespace(namespace_kind, scope_id.strip())
        memory_type = _canonical_type(kind)
        pii_flag = classify_for_write(text=text_value)
        origin = _origin_for_system_source(source)
        value: dict[str, object] = {
            "text": text_value[:2000],
            "kind": kind.strip().lower() or "fact",
            "memory_type": memory_type,
            "confidence": max(0.0, min(1.0, confidence)),
            "source": source.strip()[:64] or "system",
            "thread_id": thread_id.strip(),
            "user_id": (user_id or "").strip(),
            "org_id": (org_id or "").strip(),
            "contains_pii": pii_flag,
            MEMORY_ORIGIN_KEY: origin,
            MEMORY_TRUST_KEY: trust,
        }
        if profile_slot is not None:
            # The profile projection reads the slot from an explicit field only; the value
            # keeps the user's exact wording (display casing happens at render time).
            value[PROFILE_SLOT_KEY] = profile_slot
            value["value"] = " ".join(slot_value.split())[:512]
        await self._memory.put(namespace=namespace, key=entry_key.strip(), value=value)
        await _audit_write(
            thread_id=thread_id,
            entry_key=entry_key.strip(),
            source=source,
            contains_pii=pii_flag,
            namespace_kind=namespace_kind,
        )
        return True

    async def put_profile_slot(
        self,
        *,
        user_id: str,
        thread_id: str,
        slot: ProfileSlot,
        value: str,
        source: str = "profile_slot_capture",
        trust: MemoryTrust = "verified",
    ) -> bool:
        """Store a slot the user stated in answer to the assistant's own question.

        Same gate path as every system write (scan → PII → put → audit); the difference is
        the payload: an explicit ``profile_slot``/``value`` pair the projection can read, and
        ``trust=verified`` by default. Bare-name staging uses ``trust=inferred`` until the
        user confirms «Тебя зовут X?» (ADR 0008). ADR 0008 §2 allows ``verified`` for
        ``origin=system`` only when it is stamped deliberately — which is what this method
        is for. It is **not** ``user_hitl``: no card approved the value, the user simply
        typed it.
        """
        owner = (user_id or "").strip()
        normalized = " ".join((value or "").split())
        if not owner or not normalized:
            return False
        return await self.put_system(
            namespace_kind="user",
            scope_id=owner,
            entry_key=profile_entry_key(slot),
            text=f"{slot}: {normalized}",
            source=source,
            thread_id=thread_id,
            user_id=owner,
            kind="preference",
            confidence=1.0,
            scan_field="profile_slot_capture",
            profile_slot=slot,
            slot_value=normalized,
            trust=trust,
        )

    async def clear_profile_slot(
        self,
        *,
        user_id: str,
        slot: ProfileSlot,
        thread_id: str = "",
    ) -> bool:
        """Erase a previously stored profile slot (user denied a wrong asserted name).

        Uses ``MemoryPort.forget`` under the user namespace — same key ``put_profile_slot``
        wrote. No scan/PII gate: there is no new payload, only removal of a bad fact.
        """
        owner = (user_id or "").strip()
        if not owner:
            return False
        forgotten = await self._memory.forget(
            namespace=user_namespace(owner),
            key=profile_entry_key(slot),
        )
        if forgotten:
            logger.info("profile_slot.cleared", slot=slot, thread_id=(thread_id or "").strip() or "-")
        return forgotten


def _origin_for_system_source(source: str) -> MemoryOrigin:
    """Map system write source → origin (ADR 0008)."""
    normalized = source.strip().lower()
    if "compact" in normalized:
        return "compact"
    if normalized.startswith("extract") or "memory_keeper" in normalized:
        return "extract"
    return "system"


def _resolve_namespace(kind: NamespaceKind, scope_id: str) -> tuple[str, ...]:
    if kind == "user":
        return user_namespace(scope_id)
    if kind == "org":
        return org_namespace(scope_id)
    return thread_namespace(scope_id)


def _canonical_type(kind: str) -> MemoryType:
    normalized = kind.strip().lower()
    if normalized in _CANONICAL_TYPES:
        return normalized  # type: ignore[return-value]  # membership не сужает str→MemoryType (017)
    return "fact"


async def _audit_write(
    *,
    thread_id: str,
    entry_key: str,
    source: str,
    contains_pii: bool,
    namespace_kind: str,
) -> None:
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        await get_audit_logger().append_async(
            timestamp=timestamp,
            conversation_id=thread_id.strip() or "memory-write",
            event="memory_system_write",
            metadata={
                "entry_key": entry_key[:128],
                "source": source[:64],
                "namespace_kind": namespace_kind[:16],
                "contains_pii": "true" if contains_pii else "false",
            },
        )
    except Exception as exc:  # noqa: BLE001  # audit write is best-effort; the write result is kept (040)
        logger.warning("memory_write.audit_failed", error=str(exc))
