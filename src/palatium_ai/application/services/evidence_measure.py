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
    MISSING_COMPARE_SIDE,
    MISSING_QUOTES_NOT_VERBATIM,
    classify_quote,
    normalize_for_match,
)
from palatium_ai.domain.agents.evidence import (
    FINDING_KINDS,
    Coverage,
    CoverageUnit,
    Evidence,
    Finding,
    FindingKind,
    MissingScope,
    WorkerResult,
)
from palatium_ai.domain.content.page_markers import strip_page_markers
from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy
from palatium_ai.domain.policies.value_grounding import (
    FIELD_LABELS_RU,
    ValueGroundingPolicy,
)

#: ``(claim, quote)`` or ``(claim, quote, kind)`` — kind defaults to ``fact`` when omitted.
ClaimProposal = tuple[str, str] | tuple[str, str, str]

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
#: Page counting is only lawful for the parser's pagination (PDF / OCR page split).
_PAGE_UNITS: frozenset[str] = frozenset({"page"})
#: A list marker on a candidate sentence: notes quote the document behind "- " / "1. ".
_BULLET_PREFIX = re.compile(r"^(?:[-–—•*]|\d{1,3}[.)])[ \t]+")
#: Map-step notes may tag a verbatim span with ``[risk]`` / ``[gap]`` / … (document_analysis).
_KIND_PREFIX = re.compile(
    r"^\[(fact|risk|violation|recommendation|gap)\][ \t]+",
    re.IGNORECASE,
)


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
    An optional ``[kind]`` prefix on a map-note line is stripped before the quote check and
    becomes the finding's kind when the remainder is verbatim in the source.

    Our own empty-extraction notice is not a document: quoting it back is not evidence, so
    the notice body mints nothing regardless of what the answer repeats.
    """
    if ResearcherObservationPolicy.is_extraction_notice(source_text):
        return ()
    findings: list[Finding] = []
    for sentence in _sentences(answer):
        kind: FindingKind = "fact"
        body = sentence
        labeled = _KIND_PREFIX.match(sentence)
        if labeled is not None:
            kind = coerce_finding_kind(labeled.group(1).lower())
            body = sentence[labeled.end() :].strip()
        if len(body) < _MIN_QUOTE_CHARS:
            continue
        if classify_quote(body, source_text) != "verbatim":
            continue
        findings.append(
            Finding(
                claim=body[:_CLAIM_MAX_CHARS],
                kind=kind,
                evidence=(Evidence(attachment_id=attachment_id, quote=body),),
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

    For ``unit_kind == "page"`` the counts come from the parser's own ``[[page N]]``
    addressing instead — a page document must never be measured in paragraphs, and a page
    number must never be a guess (P7 owner decision 2026-12-06). A body without markers has
    no measured pagination, so the total stays ``None`` and the renderer paints no ratio.
    """
    if unit_kind in _PAGE_UNITS:
        pages = [(number, body) for number, body in _page_segments(source_text) if number is not None]
        normalized_answer = normalize_for_match(answer)
        read = sum(
            1
            for _number, body in pages
            if any(normalize_for_match(sentence) in normalized_answer for sentence in _sentences(body))
        )
        # Empty body = a *measured* empty document (0), not an unknown size. A non-empty
        # body without markers has no measured pagination (None): the renderer then paints
        # no ratio rather than borrowing a denominator.
        total = 0 if not source_text.strip() else max((number for number, _body in pages), default=None)
        return Coverage(
            unit_kind=unit_kind,
            units_total=total,
            units_read=min(read, total) if total is not None else 0,
            findings_total=len(findings),
            findings_with_evidence=len(findings),
            requirements_total=0,
            requirements_met=0,
        )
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


def coerce_finding_kind(raw: object) -> FindingKind:
    """Closed taxonomy only; unknown/absent labels become ``fact`` (fail closed, not invent)."""
    if isinstance(raw, str) and raw in FINDING_KINDS:
        return raw  # type: ignore[return-value]
    return "fact"


def _unpack_claim(row: ClaimProposal) -> tuple[str, str, FindingKind]:
    if len(row) == 3:
        claim, quote, kind = row
        return claim, quote, coerce_finding_kind(kind)
    claim, quote = row
    return claim, quote, "fact"


def findings_from_claims(
    claims: Iterable[ClaimProposal],
    *,
    attachment_id: UUID,
    source_text: str,
) -> tuple[Finding, ...]:
    """Turn the model's ``(claim, quote[, kind])`` rows into findings it cannot have invented.

    The quote is the gate: if it is not in the body the model was given, the claim is dropped.
    This is the same rule ``verify_quotes`` applies, invoked *before* the finding exists, so an
    unverifiable claim never reaches the answer or the confidence arithmetic. ``kind`` is the
    closed analysis label from the wire; without it every claim collapses to ``fact``.

    A body that is our empty-extraction notice proves nothing: a model that echoes the
    notice verbatim would otherwise turn our own sentence into "evidence".
    """
    if ResearcherObservationPolicy.is_extraction_notice(source_text):
        return ()
    findings: list[Finding] = []
    seen: set[str] = set()
    for row in claims:
        claim, quote, kind = _unpack_claim(row)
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
                kind=kind,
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


def merge_value_grounded_findings(
    *,
    answer: str,
    attachment_id: UUID,
    source_text: str,
    base: Sequence[Finding],
    user_text: str = "",
    expected_fields: Sequence[str] | None = None,
) -> tuple[Finding, ...]:
    """Merge claim-quote findings with field/value hits (factual asks only).

    Quote asks stay on the verbatim sentence path — this returns ``base`` unchanged.
    Invented values that are not contained in ``source_text`` are never minted (N10).
    An empty-extraction notice contributes no values: it is our copy, not a document.
    """
    if ResearcherObservationPolicy.is_extraction_notice(source_text):
        return tuple(_dedupe_findings(base))
    ask_class = ValueGroundingPolicy.classify_ask(user_text)
    if ask_class == "quote_required" or (ask_class != "factual_fields" and not expected_fields):
        return tuple(_dedupe_findings(base))

    fields = tuple(expected_fields) if expected_fields is not None else ValueGroundingPolicy.expected_fields_for_ask(user_text)
    hits = ValueGroundingPolicy.extract_field_hits(source_text, fields=fields)
    # Also accept answer-proposed values that actually appear in the source.
    answer_hits = ValueGroundingPolicy.extract_field_hits(answer, fields=fields)
    for hit in answer_hits:
        if ValueGroundingPolicy.find_fragment_for_value(hit.value, source_text) is not None:
            hits = (*hits, hit)
    value_findings = ValueGroundingPolicy.mint_findings(hits, attachment_id=attachment_id, source_text=source_text)
    return tuple(_dedupe_findings(tuple(base) + tuple(value_findings)))


def worker_result_from_sources(
    *,
    answer: str,
    attachment_id: UUID,
    source_text: str,
    verified: Sequence[Finding] = (),
    claims: Iterable[ClaimProposal] = (),
    unit_kind: CoverageUnit = "paragraph",
    user_text: str = "",
    expected_fields: Sequence[str] | None = None,
    chunks_inspected: int | None = None,
    read_complete: bool | None = None,
) -> WorkerResult:
    """Measured ``WorkerResult`` from two kinds of input, one denominator (SPEC-001 §5/§7).

    ``verified`` are findings already checked against the slice of text the model that produced
    them actually saw — the map step of a chunked read can only cite its own chunk, so its quotes
    are minted there. ``claims`` are ``(claim, quote)`` pairs to check against ``source_text`` now.

    ``findings_total`` counts **both** proposals. That is what makes the evidence term honest: a
    chunked answer resting on three real extracts out of eight proposals is 3/8, not 1.0 just
    because the three real ones were found first.

    P4: factual field asks also mint value-grounded findings (value ⊆ source fragment);
    quote asks keep the verbatim-only path.
    """
    if ResearcherObservationPolicy.is_extraction_notice(source_text):
        return _empty_notice_result(unit_kind=unit_kind)
    proposed = tuple(claims)
    candidates = tuple(verified) + findings_from_claims(proposed, attachment_id=attachment_id, source_text=source_text)
    findings = list(
        merge_value_grounded_findings(
            answer=answer,
            attachment_id=attachment_id,
            source_text=source_text,
            base=candidates,
            user_text=user_text,
            expected_fields=expected_fields,
        )
    )
    fields = tuple(expected_fields) if expected_fields is not None else ValueGroundingPolicy.expected_fields_for_ask(user_text)
    ask_class = ValueGroundingPolicy.classify_ask(user_text)
    pending = (
        ValueGroundingPolicy.pending_fields(expected=fields, findings=tuple(findings))
        if ask_class == "factual_fields" or expected_fields is not None
        else ()
    )
    value_extra = len(findings) - len(_dedupe_findings(candidates))
    proposed_total = len(verified) + len(proposed) + max(0, value_extra)
    coverage = coverage_from_answer(answer, source_text, findings=tuple(findings), unit_kind=unit_kind).model_copy(
        update={
            # Proposed, not surviving: the denominator of the evidence term (SPEC-001 §7).
            "findings_total": max(proposed_total, len(findings)),
            "findings_with_evidence": len(findings),
            "requirements_total": len(fields) if (ask_class == "factual_fields" or expected_fields) else 0,
            "requirements_met": len(fields) - len(pending) if (ask_class == "factual_fields" or expected_fields) else 0,
        }
    )
    # P4: value-grounded / absent-gap answers do not earn «paragraphs that appear in the
    # claim text» coverage — that metric prints «Прочитано: 0 из N» and fails honesty graders.
    # Omit the denominator (``units_total=None``) when field or gap findings dominate.
    if findings:
        value_backed = sum(1 for finding in findings if finding.requirement_ids)
        gap_backed = sum(1 for finding in findings if finding.kind == "gap")
        if value_backed + gap_backed >= max(1, len(findings) // 2):
            inspected = chunks_inspected if chunks_inspected is not None else max(value_backed, gap_backed, 1)
            coverage = coverage.model_copy(update={"units_total": None, "units_read": max(0, inspected)})
    if findings and pending and (ask_class == "factual_fields" or expected_fields is not None):
        missing_labels = tuple(FIELD_LABELS_RU.get(fid, fid) for fid in pending)
        return WorkerResult(
            status="partial",
            findings=tuple(findings),
            missing=missing_labels,
            # A pending field is not a half-written answer: whether we may say it is
            # *absent from the document* depends on how much of the body we read (H8).
            missing_scope=_missing_scope(
                source_text=source_text,
                chunks_inspected=chunks_inspected,
                read_complete=read_complete,
            ),
            read_complete=read_complete,
            coverage=coverage,
        )
    if findings:
        return WorkerResult(
            status="success",
            findings=tuple(findings),
            read_complete=read_complete,
            coverage=coverage,
        )
    missing = _empty_after_search_missing(
        user_text=user_text,
        fields=fields if (ask_class == "factual_fields" or expected_fields) else (),
    )
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=missing,
        missing_scope=_missing_scope(
            source_text=source_text,
            chunks_inspected=chunks_inspected,
            read_complete=read_complete,
        ),
        read_complete=read_complete,
        coverage=coverage,
    )


def mint_absent_gap_finding(
    *,
    attachment_id: UUID,
    source_text: str,
    user_text: str,
    topic: str | None = None,
    read_complete: bool | None = None,
) -> Finding | None:
    """Honest «не найдено» after search — claim about absence, quote = real inspected fragment.

    The claim says *where* the search found nothing. «В документе» is only lawful after a
    full read; a truncated or subset read reports the inspected part (H8).

    A refusal / empty-extraction notice is not a document: minting a finding from it would
    turn our own notice text into "evidence" that the field is absent, so it is refused.
    """
    if ResearcherObservationPolicy.evidence_incomplete(source_text):
        return None
    fragment = next((frag for frag in ValueGroundingPolicy.fragments_from_source(source_text) if len(frag) >= 8), None)
    if fragment is None:
        return None
    if classify_quote(fragment, source_text) != "verbatim":
        resolved = ValueGroundingPolicy.find_fragment_for_value(fragment[:40], source_text)
        if resolved is None or classify_quote(resolved, source_text) != "verbatim":
            return None
        fragment = resolved
    label = (topic or ValueGroundingPolicy.absent_topic(user_text) or "запрошенное условие").strip()
    scope = _missing_scope(source_text=source_text, chunks_inspected=None, read_complete=read_complete)
    if scope == "document":
        claim = f"Просмотрел документ целиком: «{label}» в документе не найдено."
    else:
        claim = f"Просмотрел часть документа: «{label}» в просмотренной части не найдено."
    return Finding(
        claim=claim[:500],
        kind="gap",
        evidence=(Evidence(attachment_id=attachment_id, quote=fragment[:2000]),),
        requirement_ids=("absent",),
    )


def _missing_scope(
    *,
    source_text: str,
    chunks_inspected: int | None,
    read_complete: bool | None = None,
) -> MissingScope:
    """How far ``missing`` may reach: whole document, or only the part we inspected (H8).

    Three inputs, in order of authority:

    * ``read_complete`` — the reader's own statement that it inspected every planned slice
      of this body (``True``) or did not (``False``);
    * an explicit truncation / empty-extraction marker in the body itself (I7: our cap hit);
    * a chunk count without a total — a subset was read, so no document-wide absence claim.

    Only ``read_complete is True`` licenses a document-wide absence claim. Everything
    else — including an unknown read — is partial: silence is not proof of a full read,
    and a false «в документе не указано» is a claim about a body we cannot prove we saw.
    """
    if read_complete is False:
        return "partial_read"
    if ResearcherObservationPolicy.evidence_incomplete(source_text):
        return "partial_read"
    if read_complete is True:
        return "document"
    if chunks_inspected is not None:
        return "partial_read"
    # Fail-closed: no statement about read completeness is not a statement of a full read.
    return "partial_read"


def _empty_after_search_missing(
    *,
    user_text: str,
    fields: Sequence[str],
) -> tuple[str, ...]:
    """Reasons for true empty-after-search (human field labels + machine codes).

    The chunk count is deliberately not encoded here. It used to ride along as
    ``chunks=all_read`` / ``chunks=4`` and reached the person through the answer's
    missing-items line, which is a service token, not a sentence (P7-1E). What was read
    is carried by the coverage axis, which has its own measured copy.
    """
    if fields:
        labels = ", ".join(FIELD_LABELS_RU.get(fid, fid) for fid in fields)
        return (f"fields={labels}", MISSING_QUOTES_NOT_VERBATIM)
    if ValueGroundingPolicy.classify_ask(user_text) == "other":
        topic = ValueGroundingPolicy.absent_topic(user_text) or "запрошенное условие"
        return (f"absent={topic}", MISSING_QUOTES_NOT_VERBATIM)
    return (MISSING_QUOTES_NOT_VERBATIM,)


def worker_result_from_multi_sources(
    *,
    answer: str,
    sources: Sequence[tuple[UUID, str]],
    verified: Sequence[Finding] = (),
    claims: Iterable[ClaimProposal] = (),
    unit_kind: CoverageUnit = "paragraph",
    user_text: str = "",
    expected_fields: Sequence[str] | None = None,
    chunks_inspected: int | None = None,
    read_complete: bool | None = None,
) -> WorkerResult:
    """Measured result over several attachment bodies (plural compare, SPEC-001 §5).

    Each claim quote is attributed to the first source that contains it as a substring —
    never to an arbitrary first file id. Coverage uses the concatenated bodies so
    ``units_total`` reflects every file that was actually read.
    """
    scoped = [(aid, text) for aid, text in sources if text.strip() and not ResearcherObservationPolicy.is_extraction_notice(text)]
    if not scoped:
        return _empty_multi_source_result(unit_kind=unit_kind)
    if len(scoped) == 1:
        only_id, only_text = scoped[0]
        return worker_result_from_sources(
            answer=answer,
            attachment_id=only_id,
            source_text=only_text,
            verified=verified,
            claims=claims,
            unit_kind=unit_kind,
            user_text=user_text,
            expected_fields=expected_fields,
            chunks_inspected=chunks_inspected,
            read_complete=read_complete,
        )
    proposed = tuple(claims)
    claim_findings = _findings_from_claims_multi(proposed, sources=scoped)
    base = _dedupe_findings(tuple(verified) + tuple(claim_findings))
    # Value-ground against each body, then dedupe.
    merged: list[Finding] = list(base)
    for aid, text in scoped:
        merged = list(
            merge_value_grounded_findings(
                answer=answer,
                attachment_id=aid,
                source_text=text,
                base=merged,
                user_text=user_text,
                expected_fields=expected_fields,
            )
        )
    findings = _dedupe_findings(merged)
    joined = "\n\n".join(text for _aid, text in scoped)
    fields = tuple(expected_fields) if expected_fields is not None else ValueGroundingPolicy.expected_fields_for_ask(user_text)
    ask_class = ValueGroundingPolicy.classify_ask(user_text)
    pending = (
        ValueGroundingPolicy.pending_fields(expected=fields, findings=tuple(findings))
        if ask_class == "factual_fields" or expected_fields is not None
        else ()
    )
    coverage = coverage_from_answer(answer, joined, findings=tuple(findings), unit_kind=unit_kind).model_copy(
        update={
            "findings_total": max(len(verified) + len(proposed), len(findings)),
            "findings_with_evidence": len(findings),
            "requirements_total": len(fields) if (ask_class == "factual_fields" or expected_fields) else 0,
            "requirements_met": len(fields) - len(pending) if (ask_class == "factual_fields" or expected_fields) else 0,
        }
    )
    if findings:
        # P1 outcome checklist: plural compare needs ≥1 verbatim quote per source body.
        if ResearcherObservationPolicy.require_verbatim_per_attachment(source_count=len(scoped)):
            covered = {f.evidence[0].attachment_id for f in findings if f.evidence}
            required = {aid for aid, _text in scoped}
            if covered != required:
                return WorkerResult(
                    status="no_evidence",
                    findings=(),
                    missing=(MISSING_COMPARE_SIDE,),
                    read_complete=read_complete,
                    coverage=coverage.model_copy(update={"findings_with_evidence": 0}),
                )
        if pending and (ask_class == "factual_fields" or expected_fields is not None):
            missing_labels = tuple(FIELD_LABELS_RU.get(fid, fid) for fid in pending)
            return WorkerResult(
                status="partial",
                findings=tuple(findings),
                missing=missing_labels,
                missing_scope=_missing_scope(
                    source_text=joined,
                    chunks_inspected=chunks_inspected,
                    read_complete=read_complete,
                ),
                read_complete=read_complete,
                coverage=coverage,
            )
        return WorkerResult(
            status="success",
            findings=tuple(findings),
            read_complete=read_complete,
            coverage=coverage,
        )
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=_empty_after_search_missing(
            user_text=user_text,
            fields=fields if (ask_class == "factual_fields" or expected_fields) else (),
        ),
        missing_scope=_missing_scope(
            source_text=joined,
            chunks_inspected=chunks_inspected,
            read_complete=read_complete,
        ),
        read_complete=read_complete,
        coverage=coverage,
    )


def _empty_notice_result(*, unit_kind: CoverageUnit) -> WorkerResult:
    """Measured result for a body that is our own empty-extraction notice.

    ``no_evidence`` with ``partial_read`` scope: nothing was read, so nothing may be
    claimed absent either (a notice is not a document with zero matches).
    """
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=(MISSING_QUOTES_NOT_VERBATIM,),
        missing_scope="partial_read",
        # Nothing was read: a notice is not a document, so no read limit is reportable.
        read_complete=False,
        coverage=Coverage(
            unit_kind=unit_kind,
            units_total=0,
            units_read=0,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _empty_multi_source_result(*, unit_kind: CoverageUnit) -> WorkerResult:
    empty = Coverage(
        unit_kind=unit_kind,
        units_total=0,
        units_read=0,
        findings_total=0,
        findings_with_evidence=0,
        requirements_total=0,
        requirements_met=0,
    )
    return WorkerResult(
        status="no_evidence",
        findings=(),
        missing=(MISSING_QUOTES_NOT_VERBATIM,),
        read_complete=False,
        coverage=empty,
    )


def _findings_from_claims_multi(
    proposed: Sequence[ClaimProposal],
    *,
    sources: Sequence[tuple[UUID, str]],
) -> list[Finding]:
    claim_findings: list[Finding] = []
    for row in proposed:
        claim, quote, kind = _unpack_claim(row)
        trimmed = (quote or "").strip()
        if len(trimmed) < _MIN_QUOTE_CHARS:
            continue
        owner = _first_source_owning_quote(sources, trimmed)
        if owner is None:
            continue
        normalized_claim = (claim or "").strip()[:_CLAIM_MAX_CHARS] or trimmed[:_CLAIM_MAX_CHARS]
        claim_findings.append(
            Finding(
                claim=normalized_claim,
                kind=kind,
                evidence=(
                    Evidence(
                        attachment_id=owner,
                        page=page_for_quote(_text_for_id(sources, owner), trimmed),
                        quote=trimmed,
                    ),
                ),
            )
        )
        if len(claim_findings) >= EVIDENCE_MAX_FINDINGS:
            break
    return claim_findings


def _dedupe_findings(candidates: Sequence[Finding]) -> list[Finding]:
    """Collapse identical quotes; merge ``requirement_ids`` so field coverage is not lost."""
    findings: list[Finding] = []
    by_quote: dict[str, int] = {}
    for finding in candidates:
        key = normalize_for_match(finding.evidence[0].quote)
        if key in by_quote:
            idx = by_quote[key]
            existing = findings[idx]
            merged_ids = tuple(dict.fromkeys((*existing.requirement_ids, *finding.requirement_ids)))
            if merged_ids != existing.requirement_ids:
                findings[idx] = existing.model_copy(update={"requirement_ids": merged_ids})
            continue
        by_quote[key] = len(findings)
        findings.append(finding)
        if len(findings) >= EVIDENCE_MAX_FINDINGS:
            break
    return findings


def _first_source_owning_quote(sources: Sequence[tuple[UUID, str]], quote: str) -> UUID | None:
    """Attachment id whose body carries ``quote`` verbatim (I3), else ``None``.

    Prefer a unique hit inside one file. When the same clause appears in several
    contracts (typical compare), attribute to the first read order — the quote is
    still real evidence, not a hallucination.
    """
    unique_hits: list[UUID] = []
    present_hits: list[UUID] = []
    for attachment_id, text in sources:
        verdict = classify_quote(quote, text)
        if verdict == "verbatim":
            unique_hits.append(attachment_id)
        elif verdict == "ambiguous_quote":
            present_hits.append(attachment_id)
    if len(unique_hits) == 1:
        return unique_hits[0]
    if unique_hits:
        return unique_hits[0]
    if present_hits:
        return present_hits[0]
    return None


def _text_for_id(sources: Sequence[tuple[UUID, str]], attachment_id: UUID) -> str:
    for aid, text in sources:
        if aid == attachment_id:
            return text
    return ""


def worker_result_from_claims(
    claims: Iterable[ClaimProposal],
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
    "ClaimProposal",
    "coerce_finding_kind",
    "coverage_from_answer",
    "findings_from_answer",
    "findings_from_claims",
    "merge_value_grounded_findings",
    "mint_absent_gap_finding",
    "page_for_quote",
    "worker_result_from_answer",
    "worker_result_from_claims",
    "worker_result_from_multi_sources",
    "worker_result_from_sources",
]
