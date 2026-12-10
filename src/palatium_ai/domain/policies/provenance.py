# src/palatium_ai/domain/policies/provenance.py

"""Provenance is earned by measurement, never inherited from a field default (ADR 0022).

The production defect this owns: ``provenance`` defaulted to ``verified`` and the turn
builder wrote ``verified`` whenever nothing had gone visibly wrong. A greeting, an
identity answer and a general-knowledge reply therefore carried the same guarantee as an
answer backed by a verbatim quote — the label was a default, not a measurement.

Three outcomes, and the third is why this module exists:

* ``verified`` — the turn was measured and at least one evidence-backed finding survived;
* ``unverified`` — the turn *claimed* an answer without measured support ("degraded
  grounding", or grounding was required and nothing was proven);
* ``not_applicable`` — no source check applied at all: greeting / identity / social /
  clarification, or an explicit policy refusal. Labelling those ``unverified`` would
  blame the answer for a check it never had to pass.

Pure domain: no I/O, no prompts, no LLM.
"""

from __future__ import annotations

from palatium_ai.domain.agents.evidence import WorkerResult
from palatium_ai.domain.content import ProvenanceState
from palatium_ai.domain.policies.types import GroundingMode

#: Task kinds whose answer is never grounded in a source: the check does not apply.
INAPPLICABLE_TASK_KINDS: frozenset[str] = frozenset(
    {
        "social_conversation",
        "identity_question",
        "clarification_needed",
    }
)


class ProvenancePolicy:
    """Pure policy: the turn's measured state → one ``ProvenanceState``."""

    @staticmethod
    def stamp(
        *,
        task_kind: str,
        grounding: GroundingMode,
        worker_result: WorkerResult | None,
        grounding_degraded: bool = False,
        policy_refusal: bool = False,
        tool_evidence: bool = False,
    ) -> ProvenanceState:
        """Decide what the boundary may claim about this answer.

        ``policy_refusal`` is not an unverified answer — it is an honest "I will not
        answer without a source". Neither the banner nor a ``verified`` label belongs on
        it, so it lands in ``not_applicable`` with the social turns.

        ``tool_evidence`` is a *measured* fact, not a model claim: the turn executed a
        read-only tool that returned a non-empty structured payload (G12). Such a payload
        usually yields no quote-backed ``Finding`` — minting one from a JSON stub would
        invent a quote (I3) — yet the answer demonstrably rests on the tool's output, so
        the turn is ``verified`` instead of ``unverified``. Refusals and degraded
        grounding keep precedence: a tool that failed does not earn the label.
        """
        if task_kind in INAPPLICABLE_TASK_KINDS or policy_refusal:
            return "not_applicable"
        if grounding_degraded:
            return "unverified"
        if tool_evidence:
            return "verified"
        if worker_result is None:
            # No measurement exists. Only a turn that *had* to be grounded owes a claim.
            return "unverified" if grounding == "required" else "not_applicable"
        if not worker_result.findings:
            return "unverified"
        return "verified"

    @staticmethod
    def renders_notice(provenance: ProvenanceState) -> bool:
        """Only ``unverified`` may paint the notice; the other two states stay silent."""
        return provenance == "unverified"


__all__ = ["INAPPLICABLE_TASK_KINDS", "ProvenancePolicy"]
