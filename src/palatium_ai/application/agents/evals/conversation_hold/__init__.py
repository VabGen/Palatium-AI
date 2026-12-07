# src/palatium_ai/application/agents/evals/conversation_hold/__init__.py

"""Long-dialog conversation-hold eval (ADR 0028 этап 2)."""

from palatium_ai.application.agents.evals.conversation_hold.fixtures import (
    assert_baseline,
    assert_pins_match,
    build_baseline_report,
    load_all_dialogs,
    observe,
    write_baseline_report,
)
from palatium_ai.application.agents.evals.conversation_hold.policy import (
    CONVERSATION_HOLD_FIXTURE_FLOOR,
    CONVERSATION_HOLD_REVISIONS,
)

__all__ = [
    "CONVERSATION_HOLD_FIXTURE_FLOOR",
    "CONVERSATION_HOLD_REVISIONS",
    "assert_baseline",
    "assert_pins_match",
    "build_baseline_report",
    "load_all_dialogs",
    "observe",
    "write_baseline_report",
]
