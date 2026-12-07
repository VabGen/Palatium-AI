# src/palatium_ai/application/agents/formatter/grounded_render.py

"""Project measured findings into a ``ContentDocument`` — no LLM (A-серия, ADR-0014).

The Formatter used to *re-tell* the worker's answer: it received prose and wrote new
prose, so a citation in the document was the model's claim about a citation. Here the
document is assembled from the measured record instead: every paragraph is a
``Finding.claim``, every ``[n]`` marker points at a ``Finding.evidence`` quote, and
``DocumentMeta.citations`` carries those quotes unchanged. Zero model calls on this
path, therefore zero risk of a second writer (I11) and zero invented anchors (I1/I3).

The renderer never decides *whether* to render — that is
``domain.policies.grounded_answer.GroundedAnswerPolicy``. It also never invents
content: no finding, no block; an empty result means "the caller must use another
path", never a blank answer.
"""

from __future__ import annotations

from collections.abc import Iterable

from palatium_ai.application.agents.formatter.coverage_lines import coverage_read_line
from palatium_ai.application.agents.formatter.messages import localized_message, missing_copy_keys
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.domain.agents.evidence import Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.attachments.citations import attachment_ids_by_label
from palatium_ai.domain.content.citations.models import CitationAnchor, CitationRef
from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    ContentBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    IconToken,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerDecision
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.shape import ShapeRecipePolicy

#: Fixed section order — a deterministic document must not reorder between runs.
_KIND_ORDER: tuple[tuple[str, str, IconToken], ...] = (
    ("fact", "grounded_kind_fact", "info"),
    ("risk", "grounded_kind_risk", "warning"),
    ("violation", "grounded_kind_violation", "danger"),
    ("recommendation", "grounded_kind_recommendation", "check"),
    ("gap", "grounded_kind_gap", "question"),
)


def render_grounded_document(
    task_input: FormatterInput,
    *,
    decision: GroundedAnswerDecision,
    confidence: float,
) -> ContentDocument | None:
    """Build the answer from findings; ``None`` means "not this path" (no empty document).

    ``None`` is also the fail-closed answer when a measured finding would not reach a
    block: a shorter answer that still claims to be the measured one is a lost finding
    (I1), not a graceful degradation.
    """
    worker_result = task_input.worker_result
    if not decision.renderable or worker_result is None or not worker_result.findings:
        return None

    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or "und"
    user_text = task_input.context_packet.user_text or ""
    labels = _source_labels(task_input)
    citations: list[CitationRef] = []
    marker_by_evidence: dict[tuple[str, int | None, str], int] = {}

    # Answer-first (2026 formatting contract): the first block is the measured verdict,
    # not chrome. A *titled* callout used to sit here, and a titled callout counts as a
    # section in ``GroundedAnswerPolicy._section_count`` — so a two-fact document passed
    # ``document_analysis`` on its own coverage note. The verdict is a plain paragraph:
    # it orients the reader in one line and is structurally invisible to the shape gate,
    # which must be earned by measured content sections. It is also why the content
    # check below reads ``content_blocks``, never ``blocks`` (F3).
    verdict = _verdict_block(worker_result, locale=locale, user_text=user_text)

    shape = ShapeRecipePolicy.coerce(task_input.context_packet.response_shape)
    content_blocks: list[ContentBlock] = []
    rendered_findings = 0
    for kind, label_key, icon in _KIND_ORDER:
        findings = [finding for finding in worker_result.findings if finding.kind == kind]
        if not findings:
            continue
        content_blocks.extend(
            _kind_blocks(
                findings,
                kind=kind,
                label_key=label_key,
                icon=icon,
                shape=shape,
                locale=locale,
                user_text=user_text,
                labels=labels,
                citations=citations,
                marker_by_evidence=marker_by_evidence,
            )
        )
        rendered_findings += len(findings)

    # Every finding the worker measured must reach a block. ``_KIND_ORDER`` and
    # ``Finding.kind`` are one closed vocabulary today, so a mismatch means the renderer
    # stopped placing a kind the worker can produce — a lost finding, not a shorter
    # answer (I1). The verdict is chrome: it never counts as the content that satisfies
    # this check (F3).
    if rendered_findings != len(worker_result.findings):
        return None
    if not any(block.type in {"paragraph", "list"} for block in content_blocks):
        return None

    blocks: list[ContentBlock] = [*([verdict] if verdict is not None else []), *content_blocks]

    missing_callout = missing_block(decision, locale=locale, user_text=user_text)
    if decision.missing and missing_callout is None:
        # I7: a partial answer that names no gap is a silent gap. The locale has no
        # ``grounded_missing_line``/``grounded_partial_title`` copy, and borrowing English
        # was removed on purpose (F4) — so the renderer declines the whole document
        # instead of publishing measured claims without the measured limit. The caller's
        # normal path (deterministic writer / honest refusal) then owns the turn.
        return None
    if missing_callout is not None:
        blocks.append(missing_callout)

    requires_review = task_input.requires_review or decision.outcome == "partial"
    # ``source_refs`` must be present *before* ``align_formatter_meta``: that boundary
    # runs ``strip_citation_markers(source_count=len(source_refs))``, and a zero count
    # deletes every ``[n]`` the projection just wrote (P4 / live N3).
    source_refs = tuple(dict.fromkeys(citation.source_ref for citation in citations))
    document = ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=tuple(blocks),
        actions=(),
        meta=DocumentMeta(
            confidence=_clamp_confidence(confidence),
            requires_review=requires_review,
            interaction="none",
            source_refs=source_refs,
        ),
    )
    aligned = align_formatter_meta(document, task_input)
    # Citation *payloads* (quote + source_id UUID) attach *after* the vocabulary pass
    # (ADR-0005): ``InternalVocabularyPolicy`` rewrites bare UUIDs in user-visible text to
    # "файл", and a ``source_id`` run through it no longer opens the source. The quote is
    # measured text and must never be scrubbed either (I3). Three values survive ``align``
    # because they are measurements, not presentation: confidence (030 п.4),
    # ``requires_review`` for a partial, and the citation list itself.
    return aligned.model_copy(
        update={
            "meta": aligned.meta.model_copy(
                update={
                    "confidence": _clamp_confidence(confidence),
                    "requires_review": requires_review,
                    "source_refs": source_refs,
                    "citations": tuple(citations),
                }
            )
        }
    )


def _kind_blocks(
    findings: list[Finding],
    *,
    kind: str,
    label_key: str,
    icon: IconToken,
    shape: str,
    locale: str,
    user_text: str,
    labels: dict[str, str],
    citations: list[CitationRef],
    marker_by_evidence: dict[tuple[str, int | None, str], int],
) -> list[ContentBlock]:
    """One measured kind in the requested form: prose, catalogue, or a headed section."""

    def marker_for(finding: Finding) -> str:
        return _markers(
            finding,
            labels=labels,
            citations=citations,
            marker_by_evidence=marker_by_evidence,
            locale=locale,
            user_text=user_text,
        )

    if _reads_as_prose(shape):
        # ``prose`` means what it says: paragraphs only, no section chrome.
        return [ParagraphBlock(text=_claim_text(finding, marker=marker_for(finding))) for finding in findings]
    if _reads_as_catalogue(shape, kind):
        # ``inventory`` is an unordered catalogue; a paragraph per item would be the
        # sibling-dump the shape contract rejects. One list, measured items only.
        items = tuple(ListItem(text=_claim_text(finding, marker=marker_for(finding))) for finding in findings)
        return [ListBlock(style="unordered", items=items)]
    heading_text = _line(label_key, locale=locale, user_text=user_text)
    paragraphs: list[ContentBlock] = [
        ParagraphBlock(text=_claim_text(finding, marker=marker_for(finding))) for finding in findings
    ]
    if not heading_text:
        # No copy for this locale: a heading would have to borrow English (F4), so the
        # measured claims carry themselves without section chrome.
        return paragraphs
    heading = HeadingBlock(level=2, text=heading_text, icon=icon)
    return [heading, *paragraphs]


def _verdict_block(
    worker_result: WorkerResult,
    *,
    locale: str,
    user_text: str,
) -> ParagraphBlock | None:
    """The answer-first line: how many measured findings, how much of the source was read.

    Measured counts only — no wording about the document's quality, no verdict the worker
    did not measure (I1). ``None`` when the locale has no copy: the caller then paints no
    line instead of an English fallback inside a non-Latin answer.

    Two sentences, two measurements: the findings count and the read coverage. The
    "findings with verbatim evidence: N of M" ratio is internal QA bookkeeping and is
    never painted (P7-1E); a missing axis drops its sentence instead of borrowing a
    number from another.
    """
    # P4: a field/value answer already speaks in values, not in bookkeeping. Printing
    # "Подтверждённых пунктов: N" + "Пунктов с дословным подтверждением: N из N" here put
    # an "N of M" metric in front of the user, and the read count was a chunk budget, not
    # coverage. Value- and gap-grounded findings (``requirement_ids``) therefore render
    # without the verdict line; the measured claims and ``[n]`` anchors carry the answer.
    if any(finding.requirement_ids for finding in worker_result.findings):
        return None
    coverage = worker_result.coverage
    body = _line("grounded_summary_body", locale=locale, user_text=user_text)
    if not body:
        return None
    sentences = [body.format(findings=len(worker_result.findings))]
    read_line = coverage_read_line(
        coverage,
        locale=locale,
        user_text=user_text,
        read_complete=worker_result.read_complete,
    )
    if read_line:
        sentences.append(read_line)
    return ParagraphBlock(text=" ".join(sentences))


def _reads_as_prose(shape: str) -> bool:
    """``prose`` forbids section chrome; every other shape may use headings."""
    return shape == "prose"


def _reads_as_catalogue(shape: str, kind: str) -> bool:
    """``inventory`` renders the catalogue kind as one unordered list, not paragraphs."""
    return shape == "inventory" and kind == "fact"


def missing_block(
    decision: GroundedAnswerDecision,
    *,
    locale: str,
    user_text: str,
) -> CalloutBlock | None:
    """Name the measured gaps; a partial answer without them would be a silent failure (I7).

    Both keys are required. The line names the gaps and the title says the answer is
    partial; a callout with only one of them either hides the limitation or prints an
    unlabelled warning. There is no English fallback (F4), so a locale that lacks either
    key gets no callout — and ``render_grounded_document`` turns that into ``None``
    rather than shipping a partial answer whose own gaps were dropped. Catalogues for
    these keys are trust copy: they are filled by human review, not by auto-translation.
    """
    if not decision.missing:
        return None
    title_key, line_key = missing_copy_keys(decision.missing_scope)
    line = _line(line_key, locale=locale, user_text=user_text)
    title = _line(title_key, locale=locale, user_text=user_text)
    if not line or not title:
        return None
    try:
        body = line.format(items="; ".join(decision.missing[:5]))
    except KeyError, IndexError, ValueError:
        return None
    return CalloutBlock(
        tone="warning",
        title=title,
        body=body,
    )


def _markers(
    finding: Finding,
    *,
    labels: dict[str, str],
    citations: list[CitationRef],
    marker_by_evidence: dict[tuple[str, int | None, str], int],
    locale: str,
    user_text: str,
) -> str:
    """Assign one stable ``[n]`` per attachment (chip), reuse across quotes from that file.

    ``align_formatter_meta`` keeps markers in ``1..len(source_refs)`` only. Numbering by
    evidence row used to mint ``[2]…[N]`` against a single filename → strip deleted them
    (P4 / live N3). One number per attachment keeps every claim chip-resolvable.
    """
    markers: list[str] = []
    # Rebuild attachment→number from prior evidence so sibling findings share the chip.
    source_number: dict[str, int] = {}
    for attachment_id, _page, _quote in marker_by_evidence:
        source_number.setdefault(attachment_id, marker_by_evidence[(attachment_id, _page, _quote)])
    for evidence in finding.evidence:
        key = (str(evidence.attachment_id), evidence.page, evidence.quote)
        number = marker_by_evidence.get(key)
        if number is None:
            attachment_id = str(evidence.attachment_id)
            number = source_number.setdefault(attachment_id, len(source_number) + 1)
            citations.append(
                _citation(
                    evidence,
                    labels=labels,
                    number=number,
                    locale=locale,
                    user_text=user_text,
                )
            )
            marker_by_evidence[key] = number
        markers.append(f"[{number}]")
    return "".join(markers)


def _citation(
    evidence: Evidence,
    *,
    labels: dict[str, str],
    number: int,
    locale: str,
    user_text: str,
) -> CitationRef:
    """``Evidence`` → client citation anchor; the quote is copied, never rewritten.

    ``number`` is the same number the ``[n]`` marker uses: an attachment with no filename
    in this turn gets a neutral localized label instead of a slice of its UUID, which was
    both unreadable and an internal identifier on screen (C13 / F11).
    """
    attachment_id = str(evidence.attachment_id)
    source_ref = labels.get(attachment_id) or _unnamed_source_ref(
        locale=locale,
        user_text=user_text,
        number=number,
    )
    anchor: CitationAnchor = "page_location" if evidence.page is not None else "char_location"
    return CitationRef(
        source_ref=source_ref,
        source_id=attachment_id,
        quote=evidence.quote,
        page=evidence.page,
        anchor=anchor,
    )


def _unnamed_source_ref(*, locale: str, user_text: str, number: int) -> str:
    """Chip text for a source the turn has no filename for (C13).

    The catalogue label ("файл №N") is preferred; a locale without that copy gets the
    bare number rather than an English line inside its script (the F4 rule). Neither form
    can leak the attachment id.
    """
    line = _line("citation_source_unnamed", locale=locale, user_text=user_text)
    try:
        return line.format(number=number) if line else f"№{number}"
    except KeyError, IndexError, ValueError:
        # A catalogue row that lost its placeholder must not kill the turn (C16).
        return f"№{number}"


def _source_labels(task_input: FormatterInput) -> dict[str, str]:
    """``attachment id → user-facing filename`` from the turn's own fences (no guessing)."""
    by_label = attachment_ids_by_label(task_input.context_packet.untrusted_context or "")
    return {attachment_id: label for label, attachment_id in by_label.items()}


def _claim_text(finding: Finding, *, marker: str) -> str:
    claim = finding.claim.strip()
    return f"{claim} {marker}".strip() if marker else claim


def _line(key: str, *, locale: str, user_text: str) -> str:
    """Localized copy for deterministic chrome; ``""`` when the locale has no key.

    No English fallback (F4): an English line inside a Han/Arabic/Hebrew answer is the
    defect this function used to create. Trust keys (``grounded_*``/``coverage_*``) also
    skip the catalog's script-family rule (Latin → ``en``, Cyrillic → ``ru``): they are
    reviewed per locale, so ``de`` gets no English gap line and ``uk`` no Russian one.
    The caller drops the line when the lookup yields nothing.
    """
    return localized_message(locale, key, user_text=user_text)


def _clamp_confidence(value: float) -> float:
    return min(max(float(value), 0.0), 1.0)


def measured_confidence(worker_result: WorkerResult) -> float:
    """Confidence of a grounded document — the measurement, never the worker's prose.

    Weights come from the shipped ``policy.yaml`` table (SPEC-001 §5): the same rule the
    terminal writer uses, so an answer rendered here cannot report a number the graph's
    own exit path would not.
    """
    from palatium_ai.application.orchestration import policy
    from palatium_ai.domain.agents.evidence import answer_confidence

    return answer_confidence(worker_result.coverage, policy.shipped_policy().confidence)


def iter_findings(worker_result: WorkerResult) -> Iterable[Finding]:
    """Stable iteration order used by tests: sections follow ``_KIND_ORDER``."""
    for kind, _label, _icon in _KIND_ORDER:
        yield from (finding for finding in worker_result.findings if finding.kind == kind)


#: A marker belongs after the sentence it anchors, not inside the next word: these
#: characters close the sentence the quote was copied from.
_SENTENCE_END = ".!?;:"


def anchor_draft_source(
    source: str,
    task_input: FormatterInput,
    *,
    locale: str,
    user_text: str,
) -> tuple[str, tuple[CitationRef, ...]]:
    """Put the measured ``[n]`` anchors into an authored draft (I3 without a rewrite).

    A ``Finding.claim`` is "one short sentence of your own summary that this quote
    supports" (Researcher contract), so the anchor is placed where the draft already
    says that sentence — never on invented text and never by rewriting a paragraph.
    Evidence whose claim *and* quote are both absent from the draft gets no citation:
    a card must point at a sentence the reader can actually see.

    Offsets are collected on the untouched source and applied right-to-left, so one
    insertion cannot shift another. Fenced code is left alone — a ``[n]`` inside a
    snippet would be part of the program, not a citation.
    """
    worker_result = task_input.worker_result
    if worker_result is None or not worker_result.findings:
        return source, ()
    labels = _source_labels(task_input)
    fences = _fence_ranges(source)
    seen: set[tuple[str, int | None, str]] = set()
    used: list[tuple[int, int]] = []
    #: ``[n]`` is the *source* chip in the client, so quotes from one attachment share its
    #: number; the panel still lists every measured quote under that source.
    source_number: dict[str, int] = {}
    placements: list[tuple[int, int, CitationRef]] = []
    for finding in worker_result.findings:
        for evidence in finding.evidence:
            key = (str(evidence.attachment_id), evidence.page, evidence.quote)
            if key in seen:
                continue
            seen.add(key)
            span = _find_anchor(source, (finding.claim, evidence.quote), fences=fences, used=used)
            if span is None:
                continue
            used.append(span)
            attachment_id = str(evidence.attachment_id)
            number = source_number.setdefault(attachment_id, len(source_number) + 1)
            placements.append(
                (
                    _sentence_end(source, span[1]),
                    number,
                    _citation(
                        evidence,
                        labels=labels,
                        number=number,
                        locale=locale,
                        user_text=user_text,
                    ),
                )
            )
    marked = source
    for insert_at, number, _ref in sorted(placements, key=lambda item: item[0], reverse=True):
        marked = f"{marked[:insert_at]} [{number}]{marked[insert_at:]}"
    return marked, tuple(ref for _at, _number, ref in placements)


def _find_anchor(
    source: str,
    needles: tuple[str, ...],
    *,
    fences: list[tuple[int, int]],
    used: list[tuple[int, int]],
) -> tuple[int, int] | None:
    """First occurrence of the claim (then the quote) outside fences and used spans."""
    for needle in needles:
        candidate = (needle or "").strip()
        if not candidate:
            continue
        start = source.find(candidate)
        while start >= 0:
            end = start + len(candidate)
            if not _inside(fences, start) and not any(start < stop and begin < end for begin, stop in used):
                return start, end
            start = source.find(candidate, start + 1)
    return None


def _inside(ranges: list[tuple[int, int]], position: int) -> bool:
    return any(begin <= position < stop for begin, stop in ranges)


def _sentence_end(source: str, end: int) -> int:
    """Where the marker goes: after the sentence's own terminator, never mid-word."""
    while end < len(source) and source[end] in " \t":
        end += 1
    if end < len(source) and source[end] in _SENTENCE_END:
        end += 1
    return end


def _fence_ranges(source: str) -> list[tuple[int, int]]:
    """Spans of fenced code blocks (an unterminated fence runs to the end)."""
    ranges: list[tuple[int, int]] = []
    opened: int | None = None
    offset = 0
    for line in source.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            if opened is None:
                opened = offset
            else:
                ranges.append((opened, offset + len(line)))
                opened = None
        offset += len(line)
    if opened is not None:
        ranges.append((opened, len(source)))
    return ranges


__all__ = [
    "anchor_draft_source",
    "iter_findings",
    "measured_confidence",
    "missing_block",
    "render_grounded_document",
]
