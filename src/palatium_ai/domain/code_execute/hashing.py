# src/palatium_ai/domain/code_execute/hashing.py

"""Canonical hash for HITL-bound code payloads (ADR 0029)."""

from __future__ import annotations

import hashlib


def code_sha256(source: str) -> str:
    """SHA-256 hex of UTF-8 source; approve must match this digest exactly."""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()
