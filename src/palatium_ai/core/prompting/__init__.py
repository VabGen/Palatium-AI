# src/palatium_ai/core/prompting/__init__.py

"""Prompt assembly primitives shared by every layer (core imports nothing).

The public surface is the one fence grammar: every low-trust envelope in the
codebase (tool output, transcript, document chunk/title, HITL label/resume,
attachment notice) is built and parsed through it. Re-exported here so callers
can depend on the package rather than on a private module layout.
"""

from palatium_ai.core.prompting.fences import (
    FENCE_SPECS,
    SERVICE_MARKER,
    FenceSpec,
    block_pattern,
    break_envelope_tokens,
    close_marker,
    contains_envelope_marker,
    count_fences,
    escape_fence_markers,
    fence,
    fence_header,
    header_prefix,
    iter_fences,
    machine_envelope_pattern,
    open_pattern,
    sanitize_user_text,
    strip_all_envelopes,
)

__all__ = [
    "FENCE_SPECS",
    "SERVICE_MARKER",
    "FenceSpec",
    "block_pattern",
    "break_envelope_tokens",
    "close_marker",
    "contains_envelope_marker",
    "count_fences",
    "escape_fence_markers",
    "fence",
    "fence_header",
    "header_prefix",
    "iter_fences",
    "machine_envelope_pattern",
    "open_pattern",
    "sanitize_user_text",
    "strip_all_envelopes",
]
