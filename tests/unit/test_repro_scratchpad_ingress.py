# tests/unit/test_repro_scratchpad_ingress.py

"""Gap (2026-11-27 audit, closed 2026-11-27): the scratchpad bypassed the durable-write gates.

Every durable write path answers two questions once (``020``): does the text contain a
credential (``scan_text`` — fail closed) and is it PII (``classify_for_write`` —
classify + count)? ``SessionScratchpadService.save`` called ``MemoryPort.put`` directly,
so the pin was persisted verbatim: an AWS key and a personal e-mail sat in
``memory.entries`` with ``contains_pii`` absent and no retention clock of their own.

The scratchpad is a cache of the current thread's salient notes, re-injected into every
recall — the worst place for an unclassified credential. The contract asserted here is
the scanner's own: a durable write must not store the value. Redaction or a dropped slot
both satisfy it; the implementation drops the slot (masking a secret is still storing
it), which is what :func:`palatium_ai.application.services.session_scratchpad._admitted_slots`
does and what the sibling gate ``tests/unit/test_scratchpad_ingress.py`` pins in detail.
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.services.session_scratchpad import SCRATCHPAD_ENTRY_KEY, SessionScratchpadService
from palatium_ai.domain.memory.namespaces import thread_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

pytestmark = pytest.mark.asyncio()

_THREAD = "repro-scratchpad-thread"
_USER = "repro-scratchpad-user"
_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
_EMAIL = "ivan.petrov@example.com"


async def test_scratchpad_does_not_persist_a_secret_or_pii_verbatim() -> None:
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)
    stored = await service.save(
        SessionScratchpad(
            thread_id=_THREAD,
            slots=(ScratchpadSlot(key="credential", text=f"aws key {_AWS_KEY}; contact {_EMAIL}"),),
        ),
        user_id=_USER,
    )

    raw = await port.get(namespace=thread_namespace(_THREAD), key=SCRATCHPAD_ENTRY_KEY)
    blob = json.dumps(raw or {}, ensure_ascii=False)

    assert _AWS_KEY not in blob
    assert _EMAIL not in blob
    # Dropped, not masked: a ``[REDACTED]`` marker would still be a stored copy of the
    # fact's shape, and 020 asks a durable write to stop, not to launder the value.
    assert "[REDACTED]" not in blob
    assert stored.slots == ()
