# src/palatium_ai/application/agents/evals/conversation_hold/policy.py

"""Conversation-hold eval: long-dialog classes, floor, sha256 pins (ADR 0028 § этап 2)."""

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
        sha256="a02ccbcce68fe67878148e0f6d539a7d7530d33055f278ba9b4a98764533daab",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_turn_taking_list",
        relative_path="dialogs/turn_taking_list.json",
        sha256="164ec470e097dfc8c22dc63dff12693dfecd8e7b49ce032aef0c0ac385e9d5d1",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_turn_taking_tokens",
        relative_path="dialogs/turn_taking_tokens.json",
        sha256="b0f969cbf085206db5400b1939aa0f2336525ae6aba7f90a5344ca2e9ba12cba",
        changed_on="2026-12-01",
        hold_class="turn_taking",
    ),
    ConversationHoldRevision(
        case_id="ch_early_constraint_retained",
        relative_path="dialogs/early_constraint_retained.json",
        sha256="25bc585ad026cdce619eb45c731da82e987fa08dbcf0b42f2ba6326f78354137",
        changed_on="2026-12-01",
        hold_class="early_constraint_late_apply",
    ),
    ConversationHoldRevision(
        case_id="ch_early_constraint_overflow",
        relative_path="dialogs/early_constraint_overflow.json",
        sha256="f12d00cfc5d4d02d4a4c3dafa977007211dda4540e0b59fa55090232adf32f83",
        changed_on="2026-12-01",
        hold_class="early_constraint_late_apply",
    ),
    ConversationHoldRevision(
        case_id="ch_mid_dialog_correction",
        relative_path="dialogs/mid_dialog_correction.json",
        sha256="9ff3f056b7aeecdf3d07bdf714f906db4c5b92a26ac19e80bcd10f73b389cd30",
        changed_on="2026-12-01",
        hold_class="mid_dialog_correction",
    ),
    ConversationHoldRevision(
        case_id="ch_ordinal_anaphora",
        relative_path="dialogs/ordinal_anaphora.json",
        sha256="e9e5dc3ffd8ac89ae2364f8322ff09c781b93bb2ba58484c1bcfbaede0bd8c45",
        changed_on="2026-12-01",
        hold_class="ordinal_anaphora",
    ),
    ConversationHoldRevision(
        case_id="ch_topic_switch_and_return",
        relative_path="dialogs/topic_switch_and_return.json",
        sha256="cf3702415e5f27f04c0520369e8def159182dc3e01bd7f4ad89fd99a244edea1",
        changed_on="2026-12-01",
        hold_class="topic_switch_and_return",
    ),
    ConversationHoldRevision(
        case_id="ch_short_after_long",
        relative_path="dialogs/short_after_long.json",
        sha256="344a9f8478de8f817b29f01fee143b2a43acb4bea7020ccc321700d0a00c1a17",
        changed_on="2026-12-01",
        hold_class="short_after_long",
    ),
)
