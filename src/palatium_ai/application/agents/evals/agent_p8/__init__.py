# src/palatium_ai/application/agents/evals/agent_p8/__init__.py

"""P8 phase 0 — live-failure diagnosis over synthetic thread files and a stub EDMS."""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_p8.diagnosis import (
    P8_DIALOGS,
    P8_ME,
    P8_SED_MODES,
    P8_STATES,
    DialogRunP8,
    P8Dialog,
    P8Fixtures,
    P8Registry,
    P8State,
    P8Turn,
    build_fixtures,
    dialog_by_id,
    measure_turn,
    profile_seed,
    run_dialog,
    state_by_id,
)

__all__ = [
    "P8_DIALOGS",
    "P8_ME",
    "P8_SED_MODES",
    "P8_STATES",
    "DialogRunP8",
    "P8Dialog",
    "P8Fixtures",
    "P8Registry",
    "P8State",
    "P8Turn",
    "build_fixtures",
    "dialog_by_id",
    "measure_turn",
    "profile_seed",
    "run_dialog",
    "state_by_id",
]
