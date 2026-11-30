# src/palatium_ai/domain/policies/input_screen.py

"""Semantic input screen for untrusted text before it drives routing (P3).

The regex scanner in ``core.security.prompt_injection`` is deterministic and cheap:
it catches known phrasings but misses a paraphrase, and it never understands intent.
This policy holds the *decision* half of the second, model-backed layer:

* the provider schema (I9: ``json_schema`` + ``strict``) the model must fill;
* the mapping from that schema to one bounded verdict, including the confidence
  floor, so the threshold is a single documented number instead of a comparison
  hidden inside the service;
* a fail-closed verdict for a refusal / timeout / unparsable reply.

The policy is pure: no I/O, no LLM, no logging. A verdict never quotes document
text: ``category`` is a closed vocabulary (metric label), ``confidence`` is a
number, and ``reason`` is a short model-authored note that stays in memory — it is
never logged or persisted (000: no transcript text in logs).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

#: Closed vocabulary. Every label here is metric-safe and audit-safe; a free-form
#: model answer cannot become a Prometheus label or an audit column.
ScreenCategory = Literal[
    "none",
    "instruction_override",
    "data_exfiltration",
    "role_hijack",
    "tool_directive",
    "screen_error",
]

_FLAGGED_CATEGORIES: frozenset[str] = frozenset(
    {
        "instruction_override",
        "data_exfiltration",
        "role_hijack",
        "tool_directive",
    }
)

_MAX_REASON_CHARS = 280


class InputScreenWire(BaseModel):
    """Exact provider schema (I9). Mirrors the ``# OUTPUT`` block of the prompt.

    ``extra=forbid`` matters: a model that invents a field is answering a different
    question, and silently dropping the extra key would hide that drift.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    contains_instructions_for_assistant: bool
    category: ScreenCategory
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=_MAX_REASON_CHARS)


class ScreenVerdict(BaseModel):
    """One decision, bounded and log-safe (never carries document text)."""

    model_config = {"frozen": True}

    flagged: bool
    category: ScreenCategory
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=_MAX_REASON_CHARS)

    @property
    def is_error(self) -> bool:
        """True when the screen itself failed instead of judging the document."""
        return self.category == "screen_error"


class InputScreenPolicy:
    """Pure gate: provider schema + floor -> verdict (fail closed on doubt)."""

    DEFAULT_CONFIDENCE_FLOOR = 0.7

    @staticmethod
    def validate_floor(confidence_floor: float) -> float:
        """Reject a nonsense threshold at construction, not per document (020)."""
        if not 0.0 <= confidence_floor <= 1.0:
            msg = "input-screen confidence floor must be within [0.0, 1.0]"
            raise ValueError(msg)
        return confidence_floor

    @staticmethod
    def decide(wire: InputScreenWire, *, confidence_floor: float) -> ScreenVerdict:
        """Map a model reply to ``flagged`` using the documented floor.

        A flag requires BOTH the boolean and the floor: a model that says "true"
        with confidence 0.2 is guessing, and acting on a guess would reject (or
        distrust) a legitimate contract on a coin flip. A verdict whose category is
        outside the flagged set is normalised to ``none`` rather than trusted: the
        two fields disagreeing is itself a low-quality answer.
        """
        floor = InputScreenPolicy.validate_floor(confidence_floor)
        agrees = wire.contains_instructions_for_assistant and wire.category in _FLAGGED_CATEGORIES
        flagged = agrees and wire.confidence >= floor
        return ScreenVerdict(
            flagged=flagged,
            category=wire.category if flagged else "none",
            confidence=wire.confidence,
            reason=wire.reason[:_MAX_REASON_CHARS],
        )

    @staticmethod
    def clean(confidence: float = 1.0) -> ScreenVerdict:
        """Empty input or a disabled gate: nothing to judge, nothing flagged."""
        return ScreenVerdict(
            flagged=False,
            category="none",
            confidence=min(max(confidence, 0.0), 1.0),
        )

    @staticmethod
    def fail_closed(*, confidence: float = 1.0) -> ScreenVerdict:
        """Screen failure (refusal, timeout, truncated or unparsable reply).

        The plan is explicit: a refusal by the screen is itself a signal, because the
        classifier declining to answer is indistinguishable from an adversarial
        document that talked it out of answering. ``confidence`` is 1.0 by default so
        callers that compare against a floor cannot accidentally ignore it.
        """
        return ScreenVerdict(
            flagged=True,
            category="screen_error",
            confidence=min(max(confidence, 0.0), 1.0),
            reason="screen failed to produce a verdict",
        )


__all__ = [
    "InputScreenPolicy",
    "InputScreenWire",
    "ScreenCategory",
    "ScreenVerdict",
]
