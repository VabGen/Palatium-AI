# tests/invariants/test_i15_identifiers_are_not_redacted.py

"""I15 — the redaction boundary never rewrites an identifier (020, SPEC-006 §5).

H0 could not reproduce ``task_id=<phone>`` on the current build (audit T13: 0 corrupted
id-shaped values), so this invariant is a *ratification* of behaviour that already holds,
not a new fix — with the mutation below proving each guard is the thing keeping it true.

Two guards, each with its own mutation:

* the field-name gate (``_IDENTIFIER_FIELDS``) keeps an identifier opaque **even when its
  value looks exactly like PII** — a join key that is masked splits a turn into two half-logs
  while protecting nothing;
* the detector gate (``identifier_spans``) keeps a UUID whose first group is all digits from
  matching the phone pattern (``31143920-9965-…`` → ``<phone>-…``).
"""

from __future__ import annotations

from palatium_ai.core.logging.processors import redact_observability_strings
from palatium_ai.core.security.pii.detectors import identifier_spans

_PHONE_SHAPED_ID = "375291234567"
_DIGIT_HEAVY_UUID = "31143920-9965-4a2b-9c3d-1234567890ab"
_HEX32 = "31143920996540b89c3d1234567890ab"


def _clean(event: dict[str, object]) -> dict[str, object]:
    return redact_observability_strings(None, "info", event)  # type: ignore[arg-type]


def test_an_identifier_that_looks_like_a_phone_is_still_not_rewritten() -> None:
    event = _clean(
        {
            "turn_id": _PHONE_SHAPED_ID,
            "trace_id": _HEX32,
            "task_id": _DIGIT_HEAVY_UUID,
            "session_id": "thread-1",
            "note": "звоните +375291234567",
        }
    )

    assert event["turn_id"] == _PHONE_SHAPED_ID, "I15: a join key is opaque, not PII"
    assert event["trace_id"] == _HEX32
    assert event["task_id"] == _DIGIT_HEAVY_UUID
    # The boundary is not switched off: a real phone in a free-text field is still masked.
    assert event["note"] != "звоните +375291234567"


def test_the_detector_declares_identifier_spans() -> None:
    text = f"turn={_DIGIT_HEAVY_UUID} trace={_HEX32}"
    spans = identifier_spans(text)

    covered = {text[start:end] for start, end in spans}
    assert _DIGIT_HEAVY_UUID in covered
    assert _HEX32 in covered
