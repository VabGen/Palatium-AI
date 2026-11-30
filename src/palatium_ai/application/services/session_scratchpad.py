# src/palatium_ai/application/services/session_scratchpad.py

"""Load/save thread SessionScratchpad via MemoryPort (sync, hot-path safe)."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING, NamedTuple

from palatium_ai.application.services.pii_gate import classify_for_read, classify_for_write
from palatium_ai.core.logging import get_logger
from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text, secret_pattern_labels
from palatium_ai.domain.memory.namespaces import thread_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.memory_mutation import MemoryMutationPolicy
from palatium_ai.domain.policies.scratchpad import SessionScratchpadPolicy

if TYPE_CHECKING:
    from palatium_ai.domain.memory.ports import MemoryPort

logger = get_logger(__name__)

SCRATCHPAD_ENTRY_KEY = "session_scratchpad"


class SessionScratchpadService:
    """Thread scratchpad persistence; None memory_port → no-op empty pads.

    The pad is owner-bound (diag-doc-1): the thread namespace used to be the *only*
    thing separating two readers, so isolation rested on a convention ("nobody knows
    the thread id") rather than on identity. The stored blob now names its owner, and a
    pad that names a different owner is never served — a miss is recoverable (the pad is
    re-derived from the dialog), a cross-user read is not. Pads written before this field
    existed keep working and are adopted by the first authenticated save.

    The pad is also a *durable* write (``memory.entries``), so ``save`` answers the same
    two ingress questions as ``save_memory`` (020) — see :func:`_admitted_slots`.
    """

    def __init__(self, memory_port: MemoryPort | None) -> None:
        self._memory_port = memory_port

    async def load(self, *, thread_id: str, user_id: str | None = None) -> SessionScratchpad:
        """Load pad or empty; corrupt or foreign payloads fail soft to empty.

        Slots that the ingress gates would refuse are not served either: a pad written
        before the gate existed must not keep injecting a credential it could no longer
        store. The pad heals on its next write (the blob is rewritten without them).
        """
        tid = thread_id.strip()
        empty = SessionScratchpad(thread_id=tid, slots=())
        if self._memory_port is None or not tid:
            return empty
        raw = await self._memory_port.get(namespace=thread_namespace(tid), key=SCRATCHPAD_ENTRY_KEY)
        if raw is None:
            return empty
        owner = (user_id or "").strip()
        stored_owner = str(raw.get("user_id") or "").strip()
        if owner and stored_owner and owner != stored_owner:
            # Fail closed: a pad owned by someone else is not this turn's notes. No slot
            # text and no owner values in the log — both are user content (020).
            logger.warning("session_scratchpad.owner_mismatch", thread_id=tid, reason="foreign_pad")
            return empty
        try:
            pad = _decode_scratchpad(tid, raw)
        except (TypeError, ValueError, KeyError) as exc:
            logger.warning(
                "session_scratchpad.load_corrupt",
                thread_id=tid,
                error=str(exc)[:200],
            )
            return empty
        admitted = _admitted_slots(pad.slots, on_write=False)
        if not admitted.rejected:
            return pad
        _log_ingress_rejections("session_scratchpad.slot_not_served", thread_id=tid, admitted=admitted)
        return SessionScratchpad(thread_id=tid, slots=admitted.slots)

    async def save(self, pad: SessionScratchpad, *, user_id: str | None = None) -> SessionScratchpad:
        """Upsert the admitted pad under the thread namespace, stamped with its owner.

        Returns the pad as stored, i.e. without the slots the ingress gates refused:
        a caller that injects the return value into this turn's context cannot
        re-inject a credential the store just declined to keep.
        """
        admitted = _admitted_slots(pad.slots)
        if admitted.rejected:
            _log_ingress_rejections("session_scratchpad.slot_rejected", thread_id=pad.thread_id.strip(), admitted=admitted)
        stored = SessionScratchpad(thread_id=pad.thread_id, slots=admitted.slots)
        if self._memory_port is None:
            return stored
        tid = stored.thread_id.strip()
        if not tid:
            return stored
        value = {
            "thread_id": tid,
            "user_id": (user_id or "").strip(),
            "slots_json": json.dumps(
                [slot.model_dump() for slot in stored.slots],
                ensure_ascii=False,
            ),
            "kind": "scratchpad",
            "confidence": 1.0,
            # Every admitted slot passed the PII gate, so the row is known-clean rather
            # than unclassified: absent used to mean "nobody asked".
            "contains_pii": False,
            "text": "; ".join(slot.text for slot in stored.slots)[:2000] or "(empty scratchpad)",
        }
        await self._memory_port.put(
            namespace=thread_namespace(tid),
            key=SCRATCHPAD_ENTRY_KEY,
            value=value,
        )
        return stored

    async def refresh_from_dialog(
        self,
        *,
        thread_id: str,
        dialog: DialogTurnWindow | None,
        user_id: str | None = None,
    ) -> SessionScratchpad:
        """Merge short user intents from dialog and persist (sync, no LLM)."""
        current = await self.load(thread_id=thread_id, user_id=user_id)
        updated = SessionScratchpadPolicy.merge_from_dialog(current, dialog)
        if updated.slots == current.slots:
            return updated
        return await self.save(updated, user_id=user_id)

    async def forget_matching(self, *, thread_id: str, subject: str, user_id: str | None = None) -> tuple[str, ...]:
        """Drop pinned slots about ``subject`` after a forget was approved (060 fan-out).

        The scratchpad is a cheap cache of the thread's salient notes, injected into
        recall ahead of durable memory. A forgotten fact left pinned here keeps being
        answered in the same thread even though medium/L4 were cleared, so forget must
        clear every tier that can re-inject it. Returns the removed texts for audit.
        """
        target = subject.strip()
        if self._memory_port is None or not target:
            return ()
        current = await self.load(thread_id=thread_id, user_id=user_id)
        removed = tuple(slot.text for slot in current.slots if MemoryMutationPolicy.shares_subject(slot.text, target))
        if not removed:
            return ()
        kept = tuple(slot for slot in current.slots if slot.text not in removed)
        await self.save(SessionScratchpad(thread_id=current.thread_id, slots=kept), user_id=user_id)
        return removed

    async def supersede_matching(self, *, thread_id: str, text: str, user_id: str | None = None) -> tuple[str, ...]:
        """Drop stale pins for the subject an approved write just replaced (060 fan-out).

        Pins score above durable hits, so a pre-write pin («порт 5432») would keep
        outranking the value the human just approved («порт 5433») in this thread.
        The written text itself is kept — it is the current truth.
        """
        target = text.strip()
        if self._memory_port is None or not target:
            return ()
        current = await self.load(thread_id=thread_id, user_id=user_id)
        removed = tuple(
            slot.text
            for slot in current.slots
            if slot.text.strip() != target and MemoryMutationPolicy.shares_subject(slot.text, target)
        )
        if not removed:
            return ()
        kept = tuple(slot for slot in current.slots if slot.text not in removed)
        await self.save(SessionScratchpad(thread_id=current.thread_id, slots=kept), user_id=user_id)
        return removed


class _Admitted(NamedTuple):
    """Slots admitted by the ingress gates; the rest are reported, never stored."""

    slots: tuple[ScratchpadSlot, ...]
    secret_rules: tuple[str, ...]
    pii_rejected: int

    @property
    def rejected(self) -> bool:
        return bool(self.secret_rules) or self.pii_rejected > 0


def _admitted_slots(slots: tuple[ScratchpadSlot, ...], *, on_write: bool = True) -> _Admitted:
    """Keep only the slots that pass both durable-write gates (020).

    The pad is a row in ``memory.entries`` re-injected ahead of every recall, so it is
    the worst place for an unclassified credential. A secret stops the write
    (``scan_text`` is fail-closed — masking would still *persist* it, which 020 forbids
    for durable writes), and a slot carrying PII is not cached at all. Dropping costs
    one cache miss: the pad is re-derived from the dialog on the next turn. Masking at
    ingress was rejected instead of dropped PII because the real carrier is
    ``slots_json`` — ``mask_memory_value`` masks only the ``text`` field on read, so a
    masked pin would look clean while still holding the address.

    ``on_write`` picks which side of the gate reports to ``palatium_pii_detected_total``:
    the write path uses :func:`classify_for_write` (counts the class), a read of a pad
    stored before the gate existed uses :func:`classify_for_read` (same classifier, no
    write-boundary metric). The verdict is identical by construction, and
    ``tests/unit/test_pii_write_gate.py`` pins the parity.
    """
    kept: list[ScratchpadSlot] = []
    secret_rules: dict[str, None] = {}
    pii_rejected = 0
    for slot in slots:
        try:
            scan_text(slot.text, field="scratchpad_slot")
        except SecretScanError:
            for label in secret_pattern_labels(slot.text):
                secret_rules.setdefault(label, None)
            continue
        has_pii = classify_for_write(text=slot.text) if on_write else classify_for_read(text=slot.text)
        if has_pii:
            pii_rejected += 1
            continue
        kept.append(slot)
    return _Admitted(slots=tuple(kept), secret_rules=tuple(secret_rules), pii_rejected=pii_rejected)


def _log_ingress_rejections(event: str, *, thread_id: str, admitted: _Admitted) -> None:
    """Report refused slots by count and rule id.

    A slot key is a slug of the user's own words and a PII kind would narrow the value,
    so neither goes into the log (020): what an operator needs is that the gate fired,
    how often, and which secret rule.
    """
    logger.warning(
        event,
        thread_id=thread_id,
        rejected_secret=len(admitted.secret_rules),
        rejected_pii=admitted.pii_rejected,
        secret_rules=admitted.secret_rules,
    )


def _decode_scratchpad(thread_id: str, raw: dict[str, object]) -> SessionScratchpad:
    slots_raw = raw.get("slots_json")
    if isinstance(slots_raw, str) and slots_raw.strip():
        parsed = json.loads(slots_raw)
    elif isinstance(raw.get("slots"), list):
        parsed = raw["slots"]
    else:
        return SessionScratchpad(thread_id=thread_id, slots=())
    if not isinstance(parsed, list):
        return SessionScratchpad(thread_id=thread_id, slots=())
    slots: list[ScratchpadSlot] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        slots.append(ScratchpadSlot.model_validate(item))
    return SessionScratchpad(thread_id=thread_id, slots=tuple(slots))
