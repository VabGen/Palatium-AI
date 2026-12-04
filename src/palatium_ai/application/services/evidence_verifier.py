# src/palatium_ai/application/services/evidence_verifier.py

"""I3: a quote must be found verbatim in the text it claims to come from.

A fabricated citation is the most expensive kind of hallucination: it *looks* checkable, so
nobody checks it, and the reader cannot tell it apart from a real one. The verifier closes that
hole deterministically — no model call, no fuzzy matching, no "nearest span".

Two properties matter and are easy to lose:

* **One normalisation, fixed forever.** NFKC → collapse whitespace → casefold → ``ё``→``е``.
  Anything more (stemming, punctuation stripping, synonyms) would let a paraphrase pass as a
  quote, which is exactly the failure this module exists to catch.
* **Uniqueness, not length.** SPEC-001 §6 dropped the 20-character floor because short norms
  ("запрещено", "не допускается") are legitimate; the defence against matching a stop word is
  that the quote must occur *exactly once* in the source. An ambiguous quote is not evidence of
  *where* the claim came from, so it is dropped rather than attached to the first hit.

This module owns no text: the caller passes ``Mapping[attachment_id, text]``, because reading
attachments is I/O and the domain (``domain/agents/evidence.py``) must stay pure (000).
"""

from __future__ import annotations

import re
import unicodedata

from collections.abc import Mapping
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from palatium_ai.domain.agents.evidence import Coverage, Finding, WorkerResult

#: Whitespace runs collapse to one space; the quote's own characters are never rewritten.
_WHITESPACE_RUN = re.compile(r"\s+")

#: Machine reasons. Closed set: a reason is a code the caller can count, not prose (010).
QuoteVerdict = Literal["verbatim", "quote_not_found", "ambiguous_quote", "attachment_not_provided"]

#: ``missing[]`` entry used when verification removed every finding from a success.
MISSING_QUOTES_NOT_VERBATIM = "evidence_quotes_not_verbatim"

#: Plural compare: at least one source body has no verbatim finding (outcome checklist).
MISSING_COMPARE_SIDE = "evidence_missing_attachment_side"


def normalize_for_match(text: str) -> str:
    """The one fixed normalisation for quote comparison (SPEC-001 §4).

    Case folding and ``ё``→``е`` are part of it because the model re-types the quote: a
    capitalised or ё-spelled copy of the source sentence is the *same* evidence, and treating
    it as a hallucination would train the team to ignore the signal. Offsets are not returned
    on purpose — this module answers "is it there", the citation locator answers "where".
    """
    decomposed = unicodedata.normalize("NFKC", text or "")
    collapsed = _WHITESPACE_RUN.sub(" ", decomposed).strip()
    return collapsed.casefold().replace("ё", "е")


def classify_quote(quote: str, text: str | None) -> QuoteVerdict:
    """Where one quote stands relative to one source text."""
    if text is None:
        return "attachment_not_provided"
    needle = normalize_for_match(quote)
    if not needle:
        return "quote_not_found"
    haystack = normalize_for_match(text)
    first = haystack.find(needle)
    if first == -1:
        return "quote_not_found"
    if haystack.find(needle, first + 1) != -1:
        return "ambiguous_quote"
    return "verbatim"


class QuoteCheck(BaseModel):
    """One checked quote. ``reason`` is a code, never the quote's text (020: logs stay clean)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    finding_index: int
    attachment_id: UUID
    matched: bool
    reason: QuoteVerdict


class VerificationReport(BaseModel):
    """The cleaned result plus a per-quote verdict — what was dropped and why."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Already stripped of unmatched findings, and never ``success`` with nothing left (I1).
    result: WorkerResult
    checks: tuple[QuoteCheck, ...] = ()

    @property
    def dropped(self) -> int:
        return sum(1 for check in self.checks if not check.matched)


async def verify_quotes(result: WorkerResult, texts: Mapping[UUID, str]) -> VerificationReport:
    """Drop every finding whose evidence is not verbatim in the source text.

    A finding survives only when **all** of its evidence matched. Partial support is not
    support: a claim backed by one real quote and one invented one is exactly the kind of
    answer that reads as fully grounded, and we cannot tell which half the user will trust.

    ``async`` is intentional even though nothing awaits today: the caller resolves attachment
    texts from a blob store / cache, and the signature should not change when that becomes a
    real I/O fetch (SPEC-001 §4).
    """
    checks: list[QuoteCheck] = []
    surviving: list[Finding] = []

    for index, finding in enumerate(result.findings):
        verified = True
        for evidence in finding.evidence:
            verdict = classify_quote(evidence.quote, texts.get(evidence.attachment_id))
            matched = verdict == "verbatim"
            checks.append(
                QuoteCheck(
                    finding_index=index,
                    attachment_id=evidence.attachment_id,
                    matched=matched,
                    reason=verdict,
                )
            )
            if not matched:
                verified = False
        if verified:
            surviving.append(finding)

    # Measured, not asserted: the worker's own ``findings_total`` is overwritten by the number
    # of findings it actually proposed, and ``findings_with_evidence`` by the survivors. That
    # is the pairing the confidence arithmetic in ``Coverage`` expects (SPEC-001 §7).
    coverage = result.coverage.model_copy(
        update={
            "findings_total": len(result.findings),
            "findings_with_evidence": len(surviving),
        }
    )
    status = result.status
    missing = result.missing
    if status == "success" and not surviving:
        # I1 + I3: an empty success is banned, so losing every quote downgrades the status
        # instead of shipping a confident answer backed by nothing.
        status = "no_evidence"
    if status in {"no_evidence", "needs_clarification"} and not missing:
        missing = (MISSING_QUOTES_NOT_VERBATIM,)

    return VerificationReport(
        result=WorkerResult(
            status=status,
            findings=tuple(surviving),
            missing=missing,
            coverage=_bounded(coverage),
        ),
        checks=tuple(checks),
    )


def _bounded(coverage: Coverage) -> Coverage:
    """Keep the counts inside their invariants after a recount.

    ``findings_with_evidence <= findings_total`` always holds here by construction; the guard
    exists because a future caller may pass a pre-populated coverage whose ``findings_total``
    is larger than the findings list, and silently violating the model contract is worse than
    reporting the measured numbers.
    """
    with_evidence = min(coverage.findings_with_evidence, coverage.findings_total)
    if with_evidence == coverage.findings_with_evidence:
        return coverage
    return coverage.model_copy(update={"findings_with_evidence": with_evidence})


__all__ = [
    "MISSING_COMPARE_SIDE",
    "MISSING_QUOTES_NOT_VERBATIM",
    "QuoteCheck",
    "QuoteVerdict",
    "VerificationReport",
    "classify_quote",
    "normalize_for_match",
    "verify_quotes",
]
