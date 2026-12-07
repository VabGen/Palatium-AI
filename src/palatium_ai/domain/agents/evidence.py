# src/palatium_ai/domain/agents/evidence.py

"""Evidence contract: a worker cannot claim success without something to point at (I1, I3).

Why this module exists (SPEC-001 §1): the graph accepted a free-form worker payload, so
``findings_count=0 status=success confidence=1.0`` was a legal record. ``confidence`` came from
the model's self-report, so an empty result could look confident. Both halves are fixed here:

* ``WorkerResult`` fails closed in a ``model_validator`` — ``success`` without findings is not
  constructible, so no node can "forget" the check (030.8, 035). A check in ``nodes.py`` would
  be re-implemented wrongly by the next node.
* ``Coverage.confidence`` is arithmetic over *measured* numbers. The LLM never supplies it
  (030 п.4): a model asserting ``units_read == units_total`` would manufacture its own 0.8.

Pure domain: no I/O, no attachment text. Verbatim-quote checking needs file content, so it is a
separate service that receives the texts as an argument (SPEC-001 §4, ``verify_quotes``).
"""

from __future__ import annotations

from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Unit of coverage. Required, not defaulted: "4 of 4" means different things for pages,
#: sheets and paragraphs, so a silent default would report a metric nobody can interpret.
CoverageUnit = Literal["page", "sheet", "paragraph", "section"]

#: Worker outcome vocabulary (SPEC-001 §4). ``partial`` is not a quieter ``success``: it is a
#: result that needs another look — the graph routes it to revision or clarification.
WorkerStatus = Literal["success", "partial", "no_evidence", "needs_clarification", "failure"]

#: Closed finding taxonomy — grounded sections and the researcher wire share this set.
#: ``fact`` alone collapses ``document_analysis`` to a single «Факты» list (alive wave3).
FindingKind = Literal["fact", "risk", "violation", "recommendation", "gap"]
FINDING_KINDS: Final[frozenset[str]] = frozenset({"fact", "risk", "violation", "recommendation", "gap"})

#: Statuses whose whole purpose is to say "I could not" — they owe *reasons* instead.
_REFUSALS: frozenset[str] = frozenset({"no_evidence", "needs_clarification"})

#: What a measured gap actually covers. The distinction is a property of the *measurement*,
#: not of the wording: «Чего не хватило» is about answer coverage, «в документе не указано»
#: may only be said after the whole body was read, and a truncated read can only report
#: «в просмотренной части не нашёл» (H8 honesty about absence).
#:   * ``coverage`` — the answer is incomplete (some claims/fields still unverified);
#:   * ``document`` — the body was read in full and the sought field is absent from it;
#:   * ``partial_read`` — the body was truncated / not every chunk was inspected.
MissingScope = Literal["coverage", "document", "partial_read"]

#: One ceiling for a verbatim quote, shared by the wire schema, the prompt and the
#: value-grounding mint. A second number in a prompt is a second contract: the prompt used
#: to say 300 while the schema accepted 2000, so a table row of requisites was dropped as
#: "too long" and the turn refused on evidence that existed (P4 / N3).
QUOTE_MAX_CHARS: Final[int] = 2000


class CoverageWeights(BaseModel):
    """Weights of the confidence terms — supplied by ``policy.yaml`` (SPEC-004), not by code.

    Kept out of this module on purpose: changing a threshold is a product decision, and it
    must not require editing a domain file (055).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    evidence: float = Field(ge=0.0, le=1.0)
    coverage: float = Field(ge=0.0, le=1.0)
    requirements: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sums_to_one(self) -> CoverageWeights:
        total = self.evidence + self.coverage + self.requirements
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"веса confidence должны суммироваться в 1.0, получено {total}")
        return self


class Evidence(BaseModel):
    """One verbatim anchor into an attachment: the quote is checked against the real text (I3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    attachment_id: UUID
    page: int | None = Field(default=None, ge=1)
    locator: str | None = None  # "п.3.2" | "Лист1!B7" | "абз.4"
    #: 8, not 20: "запрещено" (9 chars) and "не допускается" (14) are legitimate short norms,
    #: and length was never what protected against accidental matches of stop words — the
    #: verifier's uniqueness check in ``safe_text`` is.
    quote: str = Field(min_length=8, max_length=QUOTE_MAX_CHARS)


class Finding(BaseModel):
    """A claim the answer makes. ``evidence`` is mandatory: a claim without an anchor is prose."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim: str = Field(min_length=1)
    kind: FindingKind
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    legal_basis: str | None = None
    requirement_ids: tuple[str, ...] = ()


class Coverage(BaseModel):
    """Measured coverage: filled by the **reader** and the verifier, never by the LLM.

    Coverage is a measurement; an assertion about it is not one. A model claiming
    ``units_read == units_total`` would manufacture its own confidence score.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_kind: CoverageUnit
    #: ``None`` = size unknown (docx without pagination, XLSX with unresolved dimensions).
    #: ``0`` = measured empty document — those are different facts and must not collapse.
    units_total: int | None = Field(default=None, ge=0)
    units_read: int = Field(ge=0)
    findings_total: int = Field(ge=0)
    findings_with_evidence: int = Field(ge=0)
    requirements_total: int = Field(ge=0)
    requirements_met: int = Field(ge=0)

    @model_validator(mode="after")
    def _bounded(self) -> Coverage:
        if self.units_total is not None and self.units_read > self.units_total:
            raise ValueError("units_read не может превышать units_total")
        if self.findings_with_evidence > self.findings_total:
            raise ValueError("findings_with_evidence не может превышать findings_total")
        if self.requirements_met > self.requirements_total:
            raise ValueError("requirements_met не может превышать requirements_total")
        return self

    def confidence(self, weights: CoverageWeights) -> float:
        """Deterministic evaluator (030 п.4) — the LLM's self-report is not an input here.

        Each axis has its own denominator rule (SPEC-001 §4), because a denominator of zero
        is a *fact*, not a value: dividing by ``max(n, 1)`` would quietly turn "no data" into
        a perfect zero and let the remaining weights vote.

        * ``findings_total == 0`` ⇒ **0.0**, early. The one lawful zero: an answer that proved
          nothing has nothing to be confident about, however many pages were read. Renormalising
          around it (the rejected narrower rule) paid 0.5 for zero evidence — see SPEC-001 §6.
        * ``units_total == 0`` ⇒ **0.0**, early. A measured empty document: there is no text to
          have verified, so the remaining axes cannot certify it.
        * ``units_total is None`` ⇒ the coverage axis is **excluded** (the reader could not
          measure the size; a term nobody measured carries no information).
        * ``requirements_total == 0`` ⇒ the requirements axis is **excluded** (the parser found
          no requirement list, so ``0 met`` is "nothing was asked", not "nothing was met").
          ``requirements_total`` comes from the parser, never from the model's payload.

        Excluded axes release their weight, and the surviving weights are renormalised by
        their sum: the score answers «how well did we do on what we could measure». With no
        measurable axis left there is no basis for a number, and 0.0 is returned rather than
        a division by zero — a bad policy row must not kill a turn.
        """
        if self.findings_total == 0:
            return 0.0
        if self.units_total == 0:
            return 0.0

        axes: list[tuple[float, float]] = [(weights.evidence, self.findings_with_evidence / self.findings_total)]
        if self.units_total is not None:
            axes.append((weights.coverage, self.units_read / self.units_total))
        if self.requirements_total > 0:
            axes.append((weights.requirements, self.requirements_met / self.requirements_total))

        measured_weight = sum(weight for weight, _term in axes)
        if measured_weight <= 0.0:
            # Every surviving axis weighs zero: the policy row measures nothing this turn did.
            return 0.0
        return round(sum(weight * term for weight, term in axes) / measured_weight, 4)


#: Confidence of an answer that owes nothing to evidence: a template the policy fixed
#: (greeting, stored identity fact, clarification card). No model wrote it and no claim is
#: unverified, so the document is complete by construction. This is *not* the self-report
#: 030 п.4 bans — that rule governs numbers a model derives about its own answer.
TEMPLATE_CONFIDENCE: Final[float] = 1.0


def answer_confidence(coverage: Coverage | None, weights: CoverageWeights) -> float:
    """Confidence of a user-facing answer built from one measurement, or from none.

    Two inputs, two lawful outcomes, one owner — the terminal writer must not invent the
    number at its call site (writer defect ③: an ``honest_exit`` over five proven findings
    was published as ``0.0``, i.e. the rule «confidence вычисляется» was replaced by a
    literal). ``None`` means the turn has no worker measurement at all: nothing was read
    and nothing was proven, which is the same zero the zero-findings branch returns.
    ``weights`` is supplied by the caller from ``policy.yaml``; this module has no threshold.
    """
    if coverage is None:
        return 0.0
    return coverage.confidence(weights)


class WorkerResult(BaseModel):
    """What a worker is allowed to say. I1 lives here so it cannot be skipped by a node.

    ``coverage`` is required and comes from the reader, not from the LLM — see
    ``Coverage``. ``missing[]`` is how a refusal names what it lacks; a refusal without
    reasons is indistinguishable from a silent failure (I7).

    **A negative result is a finding, not an empty list** (SPEC-001 §4). «Нарушений не
    выявлено» is stated as a ``fact``/``gap`` finding *about what was checked*, quoting the
    text that was checked: an empty ``findings`` cannot say whether the document was clean
    or never read, so it is not a legal ``success`` (I1) and would score 0.0 on the zero rule
    even if it were. The quote is what separates "checked and clean" from "did not look".
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: WorkerStatus
    findings: tuple[Finding, ...] = ()
    missing: tuple[str, ...] = ()
    #: What ``missing`` covers (see ``MissingScope``). Defaults to answer coverage: a caller
    #: that does not know the read completeness must not claim document-wide absence.
    missing_scope: MissingScope = "coverage"
    #: Did the reader inspect every planned slice of the body? ``None`` = not stated.
    #: Separate from ``missing_scope`` because a *successful* answer has no ``missing`` to
    #: scope, yet ``coverage_read_line`` still needs the fact: «прочитано N из M страниц»
    #: may only be painted for a partial read, and a full read has no limit to report
    #: (P7 owner decision 2026-12-06). ``None`` fails closed to the partial wording.
    read_complete: bool | None = None
    coverage: Coverage

    @model_validator(mode="after")
    def _fail_closed(self) -> WorkerResult:
        """I1 + honest refusal, enforced at construction (030.8, 035)."""
        if self.status == "success" and not self.findings:
            raise ValueError("I1: success requires >=1 finding with evidence")
        if self.status in _REFUSALS and not self.missing:
            raise ValueError(f"missing[] обязателен для статуса {self.status!r}: отказ без причин неотличим от сбоя")
        return self


__all__ = [
    "FINDING_KINDS",
    "QUOTE_MAX_CHARS",
    "TEMPLATE_CONFIDENCE",
    "Coverage",
    "CoverageUnit",
    "CoverageWeights",
    "Evidence",
    "Finding",
    "FindingKind",
    "MissingScope",
    "WorkerResult",
    "WorkerStatus",
    "answer_confidence",
]
