# src/palatium_ai/application/services/evidence_measure.py

"""Measure what a worker's answer actually cites (I1 producer).

The defect this module exists for (SPEC-001 §1) was a log line, not an exception:
``findings_count=0 status=success confidence=1.0``. The worker reported success while pointing at
nothing, and nothing in the runtime disagreed — because ``findings_count`` was only ever filled by
the analyst path.

So the producer is deliberately **not** "ask the model for findings". A model that lists its own
claims is a self-report, and a self-report is what produced ``confidence=1.0`` over an empty result
(030 п.4). Here a ``Finding`` exists only when a sentence of the answer is found **verbatim and
uniquely** in the attachment text — the same test ``verify_quotes`` applies (I3). Consequences:

* every finding is checkable by construction, so the evidence term of ``Coverage`` is measured;
* a paraphrased answer honestly reports few or no findings instead of a confident zero;
* nothing is invented: the claim text is the worker's own sentence, the quote is the document's
  own words, and the link between them is string identity.

``confidence`` is *not* computed here. Its weights live in ``policy.yaml`` (SPEC-004); a 0.5/0.3/0.2
constant in this module would be the hardcoded threshold SPEC-001 §6 rejects.
"""

from __future__ import annotations

import re

from collections.abc import Iterable, Sequence
from uuid import UUID

from palatium_ai.application.services.evidence_verifier import (
    MISSING_QUOTES_NOT_VERBATIM,
    classify_quote,
    normalize_for_match,
)
from palatium_ai.domain.agents.evidence import Coverage, CoverageUnit, Evidence, Finding, WorkerResult
from palatium_ai.domain.content.page_markers import strip_page_markers

#: A sentence is a unit the user can read on its own: line breaks and sentence punctuation.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+|\n+")
#: Mirrors ``Evidence.quote`` — a shorter fragment is not an anchor, it is a coincidence.
_MIN_QUOTE_CHARS = 8
#: Bounded like every other list crossing the graph: one answer cannot mint thousands of findings.
#: Public because the map step caps its per-chunk yield against the same number (one budget,
#: not two that drift).
EVIDENCE_MAX_FINDINGS = 40
#: Claims are user-facing text; keep them at a readable length instead of a whole paragraph.
_CLAIM_MAX_CHARS = 240
#: ``[[page N]]`` / ``[page N]`` — our own addressing vocabulary (``domain/content/page_markers``).
_PAGE_MARKER = re.compile(r"\[\[?[ \t]*page[ \t]*(\d+)[ \t]*\]\]?", re.IGNORECASE)
#: A list marker on a candidate sentence: notes quote the document behind "- " / "1. ".
_BULLET_PREFIX = re.compile(r"^(?:[-–—•*]|\d{1,3}[.)])[ \t]+")


def _sentences(text: str) -> list[str]:
    """Non-empty trimmed sentences, order preserved, duplicates collapsed.

    Page addresses are stripped first: ``[[page 1]]`` is our navigation seam, not a paragraph the
    answer could ever cite, so counting it would cap coverage below 1.0 for every paginated file.
    List markers are stripped for the same reason: a note line ``- ДОГОВОР № 15/2026`` contains the
    document's own words behind a bullet, and dropping the bullet cannot turn a quote into a match
    (the marker is not part of any sentence in the source).
    """
    seen: dict[str, None] = {}
    for chunk in _SENTENCE_BREAK.split(strip_page_markers(text or "")):
        trimmed = _BULLET_PREFIX.sub("", chunk.strip()).strip()
        if len(trimmed) >= _MIN_QUOTE_CHARS:
            seen.setdefault(trimmed, None)
    return list(seen)


def findings_from_answer(answer: str, *, attachment_id: UUID, source_text: str) -> tuple[Finding, ...]:
    """Answered sentences that the attachment really contains.

    A sentence that occurs twice in the document is skipped: ``classify_quote`` treats it as
    ``ambiguous_quote``, because "somewhere in the file" is not a citation the reader can follow.
    """
    findings: list[Finding] = []
    for sentence in _sentences(answer):
        if classify_quote(sentence, source_text) != "verbatim":
            continue
        findings.append(
            Finding(
                claim=sentence[:_CLAIM_MAX_CHARS],
                kind="fact",
                evidence=(Evidence(attachment_id=attachment_id, quote=sentence),),
            )
        )
        if len(findings) >= EVIDENCE_MAX_FINDINGS:
            break
    return tuple(findings)


def coverage_from_answer(
    answer: str,
    source_text: str,
    *,
    findings: tuple[Finding, ...],
    unit_kind: CoverageUnit = "paragraph",
) -> Coverage:
    """How much of the document the answer actually covers, in document units.

    ``units_total`` counts the document's paragraphs; ``units_read`` counts the ones whose text
    appears in the answer. A long file truncated to a prompt-sized prefix therefore reports
    ``units_read < units_total`` instead of a full-coverage ``1.0`` it never earned.
    """
    paragraphs = _sentences(source_text)
    normalized_answer = normalize_for_match(answer)
    units_read = sum(1 for paragraph in paragraphs if normalize_for_match(paragraph) in normalized_answer)
    return Coverage(
        unit_kind=unit_kind,
        units_total=len(paragraphs) if paragraphs else 0,
        units_read=min(units_read, len(paragraphs)),
        findings_total=len(findings),
        findings_with_evidence=len(findings),
        requirements_total=0,
        requirements_met=0,
    )


def page_for_quote(source_text: str, quote: str) -> int | None:
    """The page the quote sits on, read from our own ``[[page N]]`` markers.

    The model is never asked for a page number: it would guess, and a wrong page is a false
    anchor that looks authoritative. Here the number comes from the marker that actually
    precedes the text, so it is wrong only if our own extraction was wrong.

    ``None`` when the quote straddles a page boundary or the document has no markers — "we do
    not know" beats a plausible number.
    """
    if "[[" not in source_text and not _PAGE_MARKER.search(source_text):
        return None
    pages = [page for page, body in _page_segments(source_text) if classify_quote(quote, body) == "verbatim"]
    return pages[0] if len(pages) == 1 else None


def _page_segments(source_text: str) -> list[tuple[int | None, str]]:
    """Split into ``(page_number, body)`` at each marker; preamble keeps ``None``."""
    segments: list[tuple[int | None, str]] = []
    page: int | None = None
    cursor = 0
    for match in _PAGE_MARKER.finditer(source_text):
        segments.append((page, source_text[cursor : match.start()]))
        page = int(match.group(1))
        cursor = match.end()
    segments.append((page, source_text[cursor:]))
    return [(number, body) for number, body in segments if body.strip()]


def findings_from_claims(
    claims: Iterable[tuple[str, str]],
    *,
    attachment_id: UUID,
    source_text: str,
) -> tuple[Finding, ...]:
    """Turn the model's ``(claim, quote)`` pairs into findings it cannot have invented.

    The quote is the gate: if it is not in the body the model was given, the claim is dropped.
    This is the same rule ``verify_quotes`` applies, invoked *before* the finding exists, so an
    unverifiable claim never reaches the answer or the confidence arithmetic.
    """
    findings: list[Finding] = []
    seen: set[str] = set()
    for claim, quote in claims:
        trimmed = quote.strip()
        if len(trimmed) < _MIN_QUOTE_CHARS:
            continue
        if classify_quote(trimmed, source_text) != "verbatim":
            continue
        key = normalize_for_match(trimmed)
        if key in seen:
            continue
        seen.add(key)
        normalized_claim = claim.strip()[:_CLAIM_MAX_CHARS]
        if not normalized_claim:
            continue
        findings.append(
            Finding(
                claim=normalized_claim,
                kind="fact",
                evidence=(
                    Evidence(
                        attachment_id=attachment_id,
                        page=page_for_quote(source_text, trimmed),
                        quote=trimmed,
                    ),
                ),
            )
        )
        if len(findings) >= EVIDENCE_MAX_FINDINGS:
            break
    return tuple(findings)


def worker_result_from_sources(
    *,
    answer: str,
    attachment_id: UUID,
    source_text: str,
    verified: Sequence[Finding] = (),
    claims: Iterable[tuple[str, str]] = (),
    unit_kind: CoverageUnit = "paragraph",
) -> WorkerResult:
    """Measured ``WorkerResult`` from two kinds of input, one denominator (SPEC-001 §5/§7).

    ``verified`` are findings already checked against the slice of text the model that produced
    them actually saw — the map step of a chunked read can only cite its own chunk, so its quotes
    are minted there. ``claims`` are ``(claim, quote)`` pairs to check against ``source_text`` now.

    ``findings_total`` counts **both** proposals. That is what makes the evidence term honest: a
    chunked answer resting on three real extracts out of eight proposals is 3/8, not 1.0 just
    because the three real ones were found first.
    """
    proposed = tuple(claims)
    candidates = tuple(verified) + findings_from_claims(proposed, attachment_id=attachment_id, source_text=source_text)
    findings: list[Finding] = []
    seen: set[str] = set()
    for finding in candidates:
        key = normalize_for_match(finding.evidence[0].quote)
        if key in seen:
            continue
        seen.add(key)
        findings.append(finding)
        if len(findings) >= EVIDENCE_MAX_FINDINGS:
            break
    coverage = coverage_from_answer(answer, source_text, findings=tuple(findings), unit_kind=unit_kind).model_copy(
        update={
            # Proposed, not surviving: the denominator of the evidence term (SPEC-001 §7).
            "findings_total": len(verified) + len(proposed),
            "findings_with_evidence": len(findings),
        }
    )
    if findings:
        return WorkerResult(status="success", findings=tuple(findings), coverage=coverage)
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=(MISSING_QUOTES_NOT_VERBATIM,),
        coverage=coverage,
    )


def worker_result_from_claims(
    claims: Iterable[tuple[str, str]],
    *,
    answer: str,
    attachment_id: UUID,
    source_text: str,
    unit_kind: CoverageUnit = "paragraph",
) -> WorkerResult:
    """Measured ``WorkerResult`` for a synthesized answer (SPEC-001 §5).

    ``findings_total`` is what the model *proposed* and ``findings_with_evidence`` what survived
    the quote check. That pair is the honest denominator: a model that proposes ten claims and
    copies five real sentences is a 0.5 evidence term, not a 1.0 (SPEC-001 §7).
    """
    return worker_result_from_sources(
        answer=answer,
        attachment_id=attachment_id,
        source_text=source_text,
        claims=claims,
        unit_kind=unit_kind,
    )


def worker_result_from_answer(
    answer: str,
    *,
    attachment_id: UUID,
    source_text: str,
    unit_kind: CoverageUnit = "paragraph",
) -> WorkerResult:
    """Assemble the measured ``WorkerResult`` for an answer written over one attachment.

    ``no_evidence`` (not ``success``) when the answer cites nothing: I1 is a property of the
    record, and the graph decides separately what the user sees (SPEC-004 policy). Reporting the
    honest status here is what makes the violation countable.
    """
    findings = findings_from_answer(answer, attachment_id=attachment_id, source_text=source_text)
    coverage = coverage_from_answer(answer, source_text, findings=findings, unit_kind=unit_kind)
    if findings:
        return WorkerResult(status="success", findings=findings, coverage=coverage)
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=(MISSING_QUOTES_NOT_VERBATIM,),
        coverage=coverage,
    )


__all__ = [
    "EVIDENCE_MAX_FINDINGS",
    "coverage_from_answer",
    "findings_from_answer",
    "findings_from_claims",
    "page_for_quote",
    "worker_result_from_answer",
    "worker_result_from_claims",
    "worker_result_from_sources",
]
