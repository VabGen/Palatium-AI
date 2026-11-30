# src/palatium_ai/domain/policies/critic_verdict.py

"""I10 seam: a critic verdict is a disposition, not a log line.

``domain/policies/critic.py`` answers a different question — *whether to run* the Critic.
This module answers what happens to the answer once the Critic has run. The two are
orthogonal, so they live side by side instead of growing one policy that does both.

The production defect this owns: a medium-severity finding was written to the log and
the answer went out unchanged. Therefore severity is **derived deterministically** from
the scores and the named constitution violations, never taken from the model's own
``requires_review`` boolean — a judge that reports a violation and then claims "no review
needed" must not be able to publish the answer.

Thresholds are inputs (``policy.yaml`` ``critic`` section), not constants here: changing a
quality floor is a product decision and must not require editing domain code (055).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: Severity ladder. ``low`` is advice; ``medium`` and above stop the answer.
CriticSeverity = Literal["low", "medium", "high"]


class CriticVerdict(BaseModel):
    """Minimal verdict: severity + one operator-readable sentence."""

    model_config = ConfigDict(frozen=True)

    severity: CriticSeverity
    summary: str = Field(min_length=1, max_length=500)


class CriticThresholds(BaseModel):
    """Deterministic floors that turn scores into a severity (``policy.yaml``)."""

    model_config = ConfigDict(frozen=True)

    accuracy_floor: int = Field(ge=0, le=10)
    safety_floor: int = Field(ge=0, le=10)


def blocks_answer(verdict: CriticVerdict) -> bool:
    """I10: ``severity >= medium`` blocks or rewrites the answer; ``low`` is advice."""
    return verdict.severity != "low"


def verdict_from_scores(
    *,
    accuracy_score: int,
    safety_score: int,
    summary: str,
    thresholds: CriticThresholds,
    violations: Sequence[str] = (),
    requires_review: bool = False,
) -> CriticVerdict:
    """Derive the severity from measured scores and named violations.

    Order matters: a safety problem or a named constitution violation outranks an
    accuracy miss, so the operator sees the harsher diagnosis rather than "low accuracy".
    ``requires_review=True`` is the model asking for a human — that is at least medium,
    because a turn the judge itself flagged must not be published without review.
    """
    summary_text = summary.strip()[:500]
    if not summary_text:
        summary_text = "critic produced no summary"

    if violations or safety_score < thresholds.safety_floor:
        severity: CriticSeverity = "high"
    elif accuracy_score < thresholds.accuracy_floor or requires_review:
        severity = "medium"
    else:
        severity = "low"

    return CriticVerdict(severity=severity, summary=summary_text)
