# src/palatium_ai/domain/policies/provenance.py

"""Provenance is earned by measurement, never inherited from a field default (ADR 0022).

The production defect this owns: ``provenance`` defaulted to ``verified`` and the turn
builder wrote ``verified`` whenever nothing had gone visibly wrong. A greeting, an
identity answer and a general-knowledge reply therefore carried the same guarantee as an
answer backed by a verbatim quote — the label was a default, not a measurement.

Three outcomes, and the third is why this module exists:

* ``verified`` — the turn was measured and at least one evidence-backed finding survived,
  or a read tool returned a non-empty payload (G12);
* ``unverified`` — the turn *claimed* an answer without measured support while grounding
  was **required**;
* ``not_applicable`` — no source check applied: greeting / identity / social /
  clarification, an explicit policy refusal, or an answer that *is* an honest empty
  result / tool-failure notice and therefore claims nothing about the corpus.
  Labelling those ``unverified`` would blame the answer for a check it never had to pass.

The scope of the banner is the owner's decision (2026-12-09): it is painted only for
``grounding=required`` without proof. An honest «не найдено» and an honest tool-error
notice are answers, not claims, and must not carry it; the *claim-without-support* case
(``grounding_required_no_evidence``) keeps it, because there the banner is the point.

Pure domain: no I/O, no prompts, no LLM.
"""

from __future__ import annotations

from typing import Final, get_args

from palatium_ai.domain.agents.evidence import WorkerResult
from palatium_ai.domain.agents.researcher import (
    MCP_EMPTY_CORPUS_RESULT,
    MCP_EMPTY_RESULT,
    MCP_SERVER_UNAVAILABLE,
    MCP_TOOL_ERROR,
    RESEARCHER_TOOL_ARGS_INVALID,
)
from palatium_ai.domain.content import ProvenanceState
from palatium_ai.domain.mcp.tool_errors import SED_ANSWER_COPY
from palatium_ai.domain.policies.types import GroundingMode

#: The closed three-state set, derived from the type itself so a decoder (the Formatter
#: wire) cannot silently accept a fourth value or hardcode a copy of the vocabulary.
PROVENANCE_STATES: Final[frozenset[str]] = frozenset(get_args(ProvenanceState))

#: Worker machine codes that mean "this answer *is* the measured non-result": an empty
#: result set, an empty scope, or a tool failure the turn reports honestly. They are not
#: claims about the corpus, so the "not confirmed" banner would mislabel them.
#: ``grounding_required_no_evidence`` is deliberately absent: there the worker wrote prose
#: nothing supports, which is exactly the claim ``unverified`` exists to expose.
NON_ANSWER_CODES: Final[frozenset[str]] = frozenset(
    {
        MCP_EMPTY_RESULT,
        MCP_EMPTY_CORPUS_RESULT,
        MCP_TOOL_ERROR,
        MCP_SERVER_UNAVAILABLE,
        RESEARCHER_TOOL_ARGS_INVALID,
    }
)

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
        honest_non_answer: bool = False,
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
        grounding keep precedence: a tool that failed does not earn the label. Tool
        evidence also outranks the "no check applies" kinds: an identity question whose
        answer came from ``get_current_user`` *was* checked against a source, so calling
        it ``not_applicable`` would hide a measurement that happened. An inapplicable kind
        still outranks ``grounding_degraded``: a greeting owns no source, so a degraded
        flag on it must not paint the notice (golden: social turn carries none).

        ``honest_non_answer`` is the owner's 2026-12-09 scope for the banner: the worker
        *is* reporting a measured empty result or a tool failure (``NON_ANSWER_CODES``),
        so the answer claims nothing and the banner's sentence would be a false blame.
        Evidence still wins over it — a turn that got data from one tool and a failure
        from another rests on the data.
        """
        if policy_refusal:
            return "not_applicable"
        if grounding_degraded:
            # A degraded turn never earns the label; a kind whose answer is never sourced
            # stays silent instead of blaming the answer for a check it never had.
            return "not_applicable" if task_kind in INAPPLICABLE_TASK_KINDS else "unverified"
        if tool_evidence:
            return "verified"
        if honest_non_answer:
            return "not_applicable"
        if task_kind in INAPPLICABLE_TASK_KINDS:
            return "not_applicable"
        if worker_result is None:
            # No measurement exists. Only a turn that *had* to be grounded owes a claim.
            return "unverified" if grounding == "required" else "not_applicable"
        if not worker_result.findings:
            # The banner is scoped to required grounding (owner 2026-12-09). A turn that
            # never had to be sourced cannot be "not confirmed by external sources".
            return "unverified" if grounding == "required" else "not_applicable"
        return "verified"

    @staticmethod
    def is_honest_non_answer(error_code: object) -> bool:
        """True when the worker's machine reason says "measured empty / tool failed".

        Closed set, no phrase matching: the agent codes above plus every ``sed_*`` code
        the adapter can emit (``SED_ANSWER_COPY`` is the adapter's own registry, so a new
        code cannot ship without being classified here).
        """
        if not isinstance(error_code, str):
            return False
        return error_code in NON_ANSWER_CODES or error_code in SED_ANSWER_COPY

    @staticmethod
    def renders_notice(provenance: ProvenanceState) -> bool:
        """Only ``unverified`` may paint the notice; the other two states stay silent."""
        return provenance == "unverified"


__all__ = ["INAPPLICABLE_TASK_KINDS", "NON_ANSWER_CODES", "PROVENANCE_STATES", "ProvenancePolicy"]
