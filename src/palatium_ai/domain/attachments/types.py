# src/palatium_ai/domain/attachments/types.py

"""Attachment axis types (010) — single source for statuses, modes and refusal reasons."""

from __future__ import annotations

from typing import Literal

# attach — ephemeral, read-only for a turn/thread, no HITL.
# index  — durable write into knowledge, irreversible, HITL-gated (020, 070).
AttachmentMode = Literal["attach", "index"]

# Who produced the bytes. Closed registry (ADR-0040): widening it is a contract
# change, not a config switch.
#   uploaded  — the client sent them; the intake pipeline scans and parses them.
#   generated — the server rendered them from an answer (PDF/DOCX export). The
#               renderer output is trusted; only shape is validated, no scan/parse.
#   sandbox   — a code-sandbox run produced them (reserved; no producer yet).
AttachmentOrigin = Literal["uploaded", "generated", "sandbox"]

AttachmentStatus = Literal[
    "pending",  # row created, presigned URL issued, nothing uploaded yet
    "uploaded",  # client confirmed the PUT and the object exists
    "scanning",  # AV / injection pipeline running
    "ready",  # parsed and sanitized, usable in a turn
    "quarantined",  # malware or high/critical injection signal
    "indexed",  # committed to knowledge (index mode only)
    "rejected",  # refused by policy or by the security gates
    "expired",  # TTL elapsed and the blob was reclaimed
]

# Closed vocabulary for refusals: typed reasons instead of free-text errors (010, 030).
AttachmentRejectionReason = Literal[
    "size_invalid",
    "size_exceeded",
    "mime_not_allowed",
    "extension_mismatch",
    #: Declared MIME disagreed with magic-byte sniff of the uploaded bytes (020).
    "mime_mismatch",
    "filename_invalid",
    "turn_limit_exceeded",
    "not_uploaded",
    "malware_detected",
    # The AV engine could not answer (unreachable/timeout). Distinct from a
    # positive infection, but still fail-closed: unscanned content never passes.
    "scan_failed",
    "injection_detected",
    # The parser refused the bytes or could not extract text (corrupt/hostile).
    "parse_failed",
    #: OOXML macros (vbaProject) or OLE embeddings in word/embeddings/*.bin (020).
    "active_content",
    #: Raster decode would exceed pixel or dimension budget (G13).
    "image_too_large",
    #: Extracted text matched PII detectors under ``ATTACHMENTS_PII_POLICY=reject`` (G06).
    "pii_detected",
    "expired",
]

# Row metadata for extraction state (nullable columns; see ``attachments.read``).
# Closed vocabulary when set — never free-text from the client (010).
AttachmentExtractStatus = Literal["text_ok", "ocr_ok", "vision_ok", "empty"]

__all__ = [
    "AttachmentExtractStatus",
    "AttachmentMode",
    "AttachmentOrigin",
    "AttachmentRejectionReason",
    "AttachmentStatus",
]
