# src/palatium_ai/application/agents/evals/schema.py

"""Provider schemas for the offline judges (I9: ``json_schema`` + ``strict``).

Judges are eval-only, but they are still LLM structured output: a judge that silently
returns prose produces a score nobody can falsify. Each model mirrors the exact
``Return ONLY JSON`` block of its own prompt module — the three graders ask for three
different shapes, and merging them would let one rubric answer another's question (040).
"""

from __future__ import annotations

from pydantic import BaseModel


class JudgeVerdictWire(BaseModel):
    """Binary pass with a graded score (``llm_judge``, 0.0–1.0)."""

    score: float
    passed: bool
    details: str


class RubricVerdictWire(BaseModel):
    """Product-quality rubric verdict (0 | 1 | 2)."""

    score: int
    passed: bool
    details: str


class DimensionScoreWire(BaseModel):
    """One axis of the decomposed judge: a score and why, nothing else."""

    score: float
    reason: str


__all__ = ["DimensionScoreWire", "JudgeVerdictWire", "RubricVerdictWire"]
