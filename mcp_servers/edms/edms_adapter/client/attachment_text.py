# mcp_servers/edms/edms_adapter/client/attachment_text.py

"""Best-effort text/OCR extraction from SED attachment bytes (no Host handoff)."""

from __future__ import annotations

import base64
import io

from typing import Any

_DEFAULT_MAX_CHARS = 32_000
_DEFAULT_MAX_BASE64_BYTES = 64_000
_DEFAULT_MAX_DOWNLOAD_BYTES = 5_000_000


def extract_attachment_text(
    data: bytes,
    *,
    content_type: str,
    filename: str = "attachment",
    force_ocr: bool = False,
    max_chars: int = _DEFAULT_MAX_CHARS,
) -> dict[str, Any]:
    """Extract text from attachment bytes; never invent content."""
    mime = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if max_chars <= 0:
        max_chars = _DEFAULT_MAX_CHARS

    if mime.startswith("text/") or mime in {"application/json", "application/xml"}:
        text = data.decode("utf-8", errors="replace")
        truncated = len(text) > max_chars
        return {
            "text": text[:max_chars],
            "truncated": truncated,
            "extraction_source": "text_decode",
            "mime_type": mime,
        }

    if mime == "application/pdf" or filename.lower().endswith(".pdf"):
        text, source = _extract_pdf(data, force_ocr=force_ocr)
        truncated = len(text) > max_chars
        return {
            "text": text[:max_chars],
            "truncated": truncated,
            "extraction_source": source,
            "mime_type": mime or "application/pdf",
        }

    if mime.startswith("image/") or force_ocr:
        text, source = _extract_image_ocr(data)
        truncated = len(text) > max_chars
        return {
            "text": text[:max_chars],
            "truncated": truncated,
            "extraction_source": source,
            "mime_type": mime,
        }

    return {
        "text": "",
        "truncated": False,
        "extraction_source": "unsupported",
        "mime_type": mime,
        "hint": "Unsupported media for inline extract; use Host read_attachment after import",
    }


def maybe_base64(data: bytes, *, include: bool, max_bytes: int = _DEFAULT_MAX_BASE64_BYTES) -> str | None:
    """Optional capped base64; None when disabled or oversized."""
    if not include:
        return None
    if len(data) > max_bytes:
        return None
    return base64.b64encode(data).decode("ascii")


def clamp_download_bytes(data: bytes, *, max_bytes: int = _DEFAULT_MAX_DOWNLOAD_BYTES) -> tuple[bytes, bool]:
    """Truncate download for safety; return (bytes, truncated_flag)."""
    if len(data) <= max_bytes:
        return data, False
    return data[:max_bytes], True


def _extract_pdf(data: bytes, *, force_ocr: bool) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "pdf_parser_unavailable"
    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        if text:
            return text, "pdf_text_layer"
    except OSError, ValueError, TypeError:
        return "", "pdf_parse_failed"
    if force_ocr:
        return _extract_image_ocr(data)
    return "", "pdf_empty_text_layer"


def _extract_image_ocr(data: bytes) -> tuple[str, str]:
    try:
        import pytesseract

        from PIL import Image
    except ImportError:
        return "", "ocr_deps_unavailable"
    try:
        image = Image.open(io.BytesIO(data))
        text = pytesseract.image_to_string(image) or ""
        return text.strip(), "tesseract_ocr"
    except OSError, ValueError, TypeError, RuntimeError:
        return "", "ocr_failed"
