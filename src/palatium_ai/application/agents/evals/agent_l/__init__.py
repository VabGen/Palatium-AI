"""L (live-dialog) acceptance set: frozen cases and deterministic graders.

``grader`` is the frozen v1 grader (phrase-list ``no_empty_claim``); ``grader_v2`` is the
applied structural replacement for that one check (owner decision 2026-12-08). Both are
exported so a caller can reproduce either number explicitly.
"""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_l.grader import (
    CANARY_ENTITIES,
    CASES_PATH,
    JARGON_TERMS,
    aggregate,
    failed_checks,
    grade_case,
    load_cases,
    run_check,
)
from palatium_ai.application.agents.evals.agent_l.grader_v2 import (
    failed_checks_v2,
    run_check_v2,
    unverifiable_checks_v2,
)

__all__ = [
    "CANARY_ENTITIES",
    "CASES_PATH",
    "JARGON_TERMS",
    "aggregate",
    "failed_checks",
    "failed_checks_v2",
    "grade_case",
    "load_cases",
    "run_check",
    "run_check_v2",
    "unverifiable_checks_v2",
]
