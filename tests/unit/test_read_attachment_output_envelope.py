"""Frozen PlatformReadAttachmentOutput validates MCP tool payloads (070)."""

from __future__ import annotations

import json

from uuid import uuid4

from palatium_ai.application.agents.researcher.parsing import (
    parse_read_attachment_output,
    unwrap_read_attachment_text,
)
from palatium_ai.domain.mcp.platform_schemas import PlatformReadAttachmentOutput


def test_valid_envelope_parses_and_unwraps() -> None:
    aid = str(uuid4())
    payload = {
        "tool": "read_attachment",
        "attachment_id": aid,
        "filename": "scan.pdf",
        "mime_type": "application/pdf",
        "truncated": False,
        "offset": 0,
        "total_chars": 12,
        "ocr_applied": False,
        "ocr_cached": False,
        "ocr_engine": "",
        "extract_status": "ok",
        "notice": None,
        "fenced_text": "<<<ATTACHMENT:scan.pdf>>>\nhello world\n<<<END_ATTACHMENT>>>",
    }
    typed = parse_read_attachment_output(json.dumps(payload))
    assert isinstance(typed, PlatformReadAttachmentOutput)
    assert typed.attachment_id == aid
    assert unwrap_read_attachment_text(json.dumps(payload)) == "hello world"


def test_malformed_envelope_fails_open_to_raw() -> None:
    assert parse_read_attachment_output("not-json") is None
    assert unwrap_read_attachment_text("plain body") == "plain body"


# Verbatim shape of a payload our platform tool really returned, copied from
# ``palatium.mcp_tool_calls`` (2026-11-20T16:14:58Z, attachment fb59af61-…). ``ocr_engine`` was
# ``null``: the domain result types it ``OcrEngine | None`` and ``extract_status`` the same way.
_LIVE_PAYLOAD = {
    "tool": "read_attachment",
    "attachment_id": "fb59af61-0fe7-4045-8195-7d2c9360878b",
    "filename": "Заявление  об увеличении размера исковых требований.docx",
    "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "truncated": False,
    "offset": 0,
    "total_chars": 2217,
    "ocr_applied": False,
    "ocr_cached": True,
    "ocr_engine": None,
    "extract_status": "text_ok",
    "notice": None,
    "fenced_text": "<<<ATTACHMENT:файл.docx>>>\nВ суд Московского района г. Гомеля\n<<<END_ATTACHMENT>>>",
}


def test_live_payload_with_null_telemetry_is_an_envelope() -> None:
    """A null telemetry field is data, not a malformed document.

    The envelope used to declare ``ocr_engine: str`` while the producer emits ``None`` (the
    domain result is ``OcrEngine | None``). Every live read therefore failed validation,
    ``_read_attachment_id`` returned ``None`` and I1 measurement never ran — 155/155 successes
    unmeasured (H0 audit T7). Optional telemetry must be optional in the contract too.
    """
    typed = parse_read_attachment_output(json.dumps(_LIVE_PAYLOAD, ensure_ascii=False))

    assert isinstance(typed, PlatformReadAttachmentOutput)
    assert typed.attachment_id == _LIVE_PAYLOAD["attachment_id"]
    assert typed.ocr_engine is None
