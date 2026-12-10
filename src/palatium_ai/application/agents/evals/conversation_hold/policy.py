# src/palatium_ai/application/agents/evals/conversation_hold/policy.py

r"""Conversation-hold eval: long-dialog classes, floor, sha256 pins (ADR 0028 § этап 2).

``sha256`` is the canonical LF-normalised digest (``\\r\\n`` collapsed to ``\\n``, see
application/agents/evals/canonical_hash.py), so the pin does not depend on ``core.autocrlf``
and a clean LF checkout sees the same value as a Windows working copy.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, Field

#: Closed set of defect classes from ``.cursor/plans/conversation-first-writer.md``.
ConversationHoldClass = Literal[
    "turn_taking",
    "early_constraint_late_apply",
    "mid_dialog_correction",
    "ordinal_anaphora",
    "topic_switch_and_return",
    "short_after_long",
]

#: Floor = one fixture per class; turn_taking and early_constraint may expand.
CONVERSATION_HOLD_FIXTURE_FLOOR: Final[int] = 6

#: Long enough for «constraint from turn 1 applied at turn 8+»; still diagnosable.
CONVERSATION_HOLD_MAX_TURNS: Final[int] = 24

#: Minimum turns for the early-constraint class (setup + fill + check).
CONVERSATION_HOLD_EARLY_CONSTRAINT_MIN_TURNS: Final[int] = 15


class ConversationHoldRevision(BaseModel, frozen=True):
    """Pinned dialog artifact — silent swap fails CI."""

    case_id: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    changed_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    hold_class: ConversationHoldClass


#: Update pin when editing a dialog under tests/fixtures/conversation_hold/dialogs/.
#: Digests filled by ``scripts/refresh_conversation_hold_pins.py`` (or the unit test helper).
CONVERSATION_HOLD_REVISIONS: tuple[ConversationHoldRevision, ...] = (
    ConversationHoldRevision(
        case_id="ch_turn_taking_quiz",
        relative_path="dialogs/turn_taking_quiz.json",
        sha256="53b138f98d466edae518da15046da84485e1717ddb6e68348ead6ec1ecf3378c",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_turn_taking_list",
        relative_path="dialogs/turn_taking_list.json",
        sha256="56be5fc61bc6576eec1255a1b6e0afc5905bca33125087a7ffb8abad4cbc9001",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_turn_taking_tokens",
        relative_path="dialogs/turn_taking_tokens.json",
        sha256="e958e643b28a4f1fad7c7ec7b64f6f68cae54f66f04b64924986d41f6c17464f",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_early_constraint_retained",
        relative_path="dialogs/early_constraint_retained.json",
        sha256="d6d0185725a1b9d0df8f64a60d237f4548b4444ec84a1c63aa4564b5faad693e",
        changed_on="2026-12-01",
        hold_class="early_constraint_late_apply",
    ),
    ConversationHoldRevision(
        case_id="ch_early_constraint_overflow",
        relative_path="dialogs/early_constraint_overflow.json",
        sha256="84f05edf5ba8398e33cbf0ac0db14b7307a232f42b47863f31957ebeb28c9929",
        changed_on="2026-12-01",
        hold_class="early_constraint_late_apply",
    ),
    ConversationHoldRevision(
        case_id="ch_mid_dialog_correction",
        relative_path="dialogs/mid_dialog_correction.json",
        sha256="843a9f5293d85d6be78f07f5b8407c309cc01fa61b8c26ed9eb2ac81b98bd71d",
        changed_on="2026-12-01",
        hold_class="mid_dialog_correction",
    ),
    ConversationHoldRevision(
        case_id="ch_ordinal_anaphora",
        relative_path="dialogs/ordinal_anaphora.json",
        sha256="52d1546b0b1a6deea6969c6dd139524cd01edb2185da44c36258f93bbfb62a81",
        changed_on="2026-12-01",
        hold_class="ordinal_anaphora",
    ),
    ConversationHoldRevision(
        case_id="ch_topic_switch_and_return",
        relative_path="dialogs/topic_switch_and_return.json",
        sha256="24d0f053122025f4e482bfa0c4865e189a4fa1ca149a277869f033b852cea1e7",
        changed_on="2026-12-01",
        hold_class="topic_switch_and_return",
    ),
    ConversationHoldRevision(
        case_id="ch_short_after_long",
        relative_path="dialogs/short_after_long.json",
        sha256="6e6866b2504b0fc275c9ae68781a80c2cd4cae75febd4375d16bd33f8d65fb40",
        changed_on="2026-12-01",
        hold_class="short_after_long",
    ),
)
