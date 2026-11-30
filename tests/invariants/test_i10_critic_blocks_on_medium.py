"""I10 — a critic finding of ``severity >= medium`` blocks or edits the answer.

Logging is not a decision. The production defect: a medium-severity constitution violation
was written to the log and the answer went out unchanged, so the gate existed only in the
metrics. ``blocks_answer`` is the seam: severity is the input, the answer's fate is the output.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.support.invariants import require_module

_SPEC = "SPEC-004 §4.1"
_MODULE = "palatium_ai.domain.policies.critic_verdict"


def _policy() -> Any:
    return require_module(_MODULE, symbol="blocks_answer", spec=_SPEC)


def test_low_severity_does_not_block() -> None:
    policy = _policy()
    verdict = policy.CriticVerdict(severity="low", summary="стилистическое замечание")
    assert policy.blocks_answer(verdict) is False, "a low finding is advice, not a stop"


@pytest.mark.parametrize("severity", ("medium", "high"))
def test_medium_and_above_block(severity: str) -> None:
    policy = _policy()
    verdict = policy.CriticVerdict(severity=severity, summary="ответ не подтверждён источником")
    assert policy.blocks_answer(verdict) is True, (
        f"I10: severity={severity!r} must block or force an edit — a logged-but-published "
        "violation is the failure this invariant exists to prevent"
    )
