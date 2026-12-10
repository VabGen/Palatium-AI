# src/palatium_ai/application/agents/evals/multi_turn/policy.py

r"""§5 multi-turn fixture floor + sha256 pins (hand-authored dialogs).

``sha256`` is the canonical LF-normalised digest (``\\r\\n`` collapsed to ``\\n``, see
application/agents/evals/canonical_hash.py): one value for a CRLF working copy and a clean
LF checkout, so the pin describes the dialog and not ``core.autocrlf``.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, Field

#: Floor, not ceiling — expand after triage (same pattern as conflict fixtures).
MULTI_TURN_FIXTURE_FLOOR: Final[int] = 5

#: Max turns per dialog (setup → trigger → check stays diagnosable).
MULTI_TURN_MAX_TURNS: Final[int] = 4


class MultiTurnRevision(BaseModel, frozen=True):
    """Pinned dialog artifact — silent swap fails CI."""

    case_id: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    changed_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


#: Update pin when editing a dialog under tests/fixtures/multi_turn/dialogs/.
MULTI_TURN_REVISIONS: tuple[MultiTurnRevision, ...] = (
    MultiTurnRevision(
        case_id="mt_like_last_time_with_prior",
        relative_path="dialogs/like_last_time_with_prior.json",
        sha256="e4bb23ae2ddfdd3212188b89f395f5ae16ebdf7f9181808b51719a04c009ee80",
        changed_on="2026-11-16",
    ),
    MultiTurnRevision(
        case_id="mt_topic_switch",
        relative_path="dialogs/topic_switch.json",
        sha256="e0a5a07d3ef3de7d134b05346f425f5f7580dbb4793ee6a181b739cf78f3c034",
        changed_on="2026-11-16",
    ),
    MultiTurnRevision(
        case_id="mt_requirement_refine",
        relative_path="dialogs/requirement_refine.json",
        sha256="bb1bf4789da7be1f8f6eb4d2916c79bf1b92d2f8a68731903d0b922987774d14",
        changed_on="2026-11-16",
    ),
    MultiTurnRevision(
        case_id="mt_correction_accept",
        relative_path="dialogs/correction_accept.json",
        sha256="38a905b6d61e3f416303c29522a225a393bd348b4cae8d06019ab52e7763f197",
        changed_on="2026-11-16",
    ),
    MultiTurnRevision(
        case_id="mt_explicit_reset",
        relative_path="dialogs/explicit_reset.json",
        sha256="b0eb2260c5398c1187b8b2c6e99ccc750914c7188c7ec98cd3a78ce0897265cd",
        changed_on="2026-11-16",
    ),
    MultiTurnRevision(
        case_id="mt_reset_then_incomplete",
        relative_path="dialogs/reset_then_incomplete.json",
        sha256="0e0b45104d2631646ad967032e7c18126f996da06668ef62ab6c7a88e18cc657",
        changed_on="2026-11-16",
    ),
)
