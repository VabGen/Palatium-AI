# src/palatium_ai/core/observability/redaction.py

"""PII/token redaction for observability boundaries.

Contract:
  - Pure function, idempotent, no I/O.
  - Applied at every observability boundary: logger, metrics helpers, OTel.
  - Never applied to user-facing responses (user's own data).
  - PII patterns come from ``domain/pii`` (one registry); this module only adds the
    log-only classes (tokens, JWT, filesystem paths) and the truncation policy.
"""

from __future__ import annotations

import hashlib
import re

from typing import Final

from palatium_ai.core.security.pii import scan_pii, scrub_pii
from palatium_ai.core.security.pii.detectors import identifier_spans

DEFAULT_MAX_LEN: Final = 256

#: Longer than any span in the registry — UUID 36, IBAN 34, card 24 — so a cut at the
#: limit never lands past the end of a span that straddles it.
_BOUNDARY_WINDOW: Final = 96

#: Log-only classes. Tokens/paths are not PII, and secrets stay in the scanner (020).
_PATTERNS: Final[list[tuple[re.Pattern[str], str]]] = [
    (
        re.compile(r"\b(sk|pk|ghp|gho|AKIA|xox[baprs])[-_][A-Za-z0-9_-]{16,}\b"),
        "<token>",
    ),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "<jwt>",
    ),
    (re.compile(r"(?:/Users/|/home/|C:\\Users\\)[^\s]+"), "<path>"),
]


def _safe_cut(text: str, max_len: int) -> int:
    """``max_len``, moved right past any span it would cut in half.

    Order matters and used to be wrong (C2): truncating *before* scanning severs a UUID
    or a phone at the limit, which disarms the identifier guard — the phone detector then
    eats the remnant and the join key comes out as ``<phone>-42c6-…``. A severed phone
    also loses its last digits and stops looking like a phone at all.

    Both spans are shorter than the window, so a bounded peek past the limit finds every
    span that straddles the cut; the cut then moves to the end of that span. ``max_len``
    stays a floor, never a ceiling that breaks a token in half.
    """
    if len(text) <= max_len:
        return len(text)
    window = text[: max_len + _BOUNDARY_WINDOW]
    spans = list(identifier_spans(window))
    spans.extend((finding.start, finding.end) for finding in scan_pii(window, profile="observability").findings)
    cut = max_len
    for start, end in sorted(spans):
        if start < cut < end:
            cut = end
    return min(cut, len(text))


def redact(text: str | None, *, max_len: int = DEFAULT_MAX_LEN) -> str | None:
    """Truncate then mask PII/token-shaped substrings. Idempotent on already-masked text."""
    if not text:
        return text
    out = scrub_pii(text[: _safe_cut(text, max_len)], profile="observability", style="angle")
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out


def hash8(text: str | None) -> str:
    """Stable, non-reversible short hash for grouping without PII."""
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def bucket_len(text: str | None) -> str:
    """Cardinality-safe length bucket."""
    if not text:
        return "empty"
    n = len(text)
    if n < 50:
        return "0-50"
    if n < 200:
        return "50-200"
    if n < 1000:
        return "200-1k"
    return "1k+"


def set_query_span_attributes(span: object, query: str | None, *, capture_raw: bool = False) -> None:
    """Attach query.hash / query.len_bucket; raw query only when capture_raw (dev)."""
    set_attribute = getattr(span, "set_attribute", None)
    if not callable(set_attribute):
        return
    set_attribute("query.hash", hash8(query))
    set_attribute("query.len_bucket", bucket_len(query))
    if capture_raw and query:
        set_attribute("query", redact(query) or "")
