# src/palatium_ai/application/agents/evals/canonical_hash.py

"""Canonical sha256 for frozen eval artifacts (line endings are not content).

Why this module exists. ``.gitattributes`` declares ``*.py text eol=lf``, so a clean
checkout hands the same module over as LF on every OS, while a long-lived Windows working
copy may still hold CRLF. Every freeze pin in the eval layer (G, H, L, the multi-turn and
conversation-hold dialogs, the uncertainty manifest, the EDMS label set) used to hash raw
bytes, which made one grader "frozen" for its author and "unfrozen" in CI — the pin
described the author's ``git config core.autocrlf`` instead of the criteria.

The rule is one line: hash the **content**, i.e. the bytes with ``CRLF`` collapsed to
``LF``. Nothing else is normalised (no trailing-space trimming, no re-encoding), so a pin
still fails on any real edit to a criterion, case or threshold. ``tests/unit/
test_canonical_hash.py`` proves both directions: CRLF and LF copies of the same text hash
equal, and a one-character edit does not.

Precedent in this repository: ``tests/unit/test_k0_skill_requests_frozen.py`` and
``tests/eval/test_skill_hybrid_k0_split.py`` already normalise before hashing; this module
is the shared owner of that rule so the next pin does not copy it a third time.
"""

from __future__ import annotations

import hashlib

from pathlib import Path

_CRLF = b"\r\n"
_LF = b"\n"

#: Chunk size for file reads: big enough to keep syscalls down, small enough to stay flat.
_READ_CHUNK = 65536


def normalize_newlines(data: bytes) -> bytes:
    """Collapse ``CRLF`` to ``LF``; every other byte is preserved verbatim."""
    return data.replace(_CRLF, _LF)


def sha256_canonical_bytes(data: bytes) -> str:
    """Lowercase hex sha256 of ``data`` after newline normalisation."""
    return hashlib.sha256(normalize_newlines(data)).hexdigest()


def sha256_canonical_file(path: Path) -> str:
    """Canonical sha256 of a file: the same digest for a CRLF and an LF checkout."""
    return sha256_canonical_bytes(path.read_bytes())


__all__ = [
    "normalize_newlines",
    "sha256_canonical_bytes",
    "sha256_canonical_file",
]
