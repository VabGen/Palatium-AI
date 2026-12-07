"""Grounded render: findings are *projected* into the answer, never re-told (ADR-0014).

The renderer is the last defence of I1/I3 on the presentation side: no model runs on
this path, so a quote in ``meta.citations`` is the measured ``Evidence.quote`` itself
and a paragraph is the measured ``Finding.claim`` itself. These tests pin that the
document cannot contain a sentence the worker did not measure — the old Formatter
rewrote the worker's prose, and that rewrite is exactly how an unanchored claim
entered a "grounded" answer.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from palatium_ai.application.agents.formatter import grounded_render
from palatium_ai.application.agents.formatter.grounded_render import (
    iter_findings,
    render_grounded_document,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, HeadingBlock, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_ATTACHMENT_ID = uuid4()

_QUOTE_FACT = "Договор заключён на одиннадцать месяцев с даты подписания."
_QUOTE_RISK = "Индексация не ограничена верхним пределом."
_QUOTE_GAP = "Срок возврата обеспечительного платежа не указан."
_QUOTE_UNKNOWN = "Оплата производится двумя частями."


def _fence(attachment_id: UUID, filename: str) -> str:
    return f"<<<UNTRUSTED_TOOL_OUTPUT source=attachment:{attachment_id}:{filename}>>>\nтекст\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>\n"


def _task(
    *,
    worker_result: WorkerResult | None,
    missing: tuple[str, ...] = (),
    requires_review: bool = False,
    locale: str = "ru-RU",
    untrusted_context: str = "",
    shape: str = "auto",
) -> FormatterInput:
    return FormatterInput(
        task_id="t-grounded",
        context_packet=ContextPacket(
            task_id="t-grounded",
            user_text="проверь договор",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
            response_shape=shape,  # type: ignore[arg-type]
            untrusted_context=untrusted_context,
        ),
        worker_summary="черновик воркера",
        worker_result=worker_result,
        worker_missing=missing,
        response_locale=locale,
        requires_review=requires_review,
    )


def _evidence(quote: str, *, attachment_id: UUID = _ATTACHMENT_ID, page: int | None = 1) -> Evidence:
    return Evidence(attachment_id=attachment_id, page=page, quote=quote)


def _finding(claim: str, kind: str, *evidence: Evidence) -> Finding:
    return Finding(claim=claim, kind=kind, evidence=evidence or (_evidence(_QUOTE_UNKNOWN),))  # type: ignore[arg-type]


def _measured(*findings: Finding, status: str = "success", missing: tuple[str, ...] = ()) -> WorkerResult:
    return WorkerResult(
        status=status,  # type: ignore[arg-type]
        findings=findings,
        missing=missing,
        coverage=Coverage(
            unit_kind="page",
            units_total=4,
            units_read=4,
            findings_total=len(findings),
            findings_with_evidence=len(findings),
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _render(task_input: FormatterInput, *, confidence: float = 0.8) -> ContentDocument | None:
    decision = GroundedAnswerPolicy.decide(
        worker_result=task_input.worker_result,
        task_kind=task_input.context_packet.task_kind,
        grounding="required",
        response_shape=task_input.context_packet.response_shape,
        missing=task_input.worker_missing,
    )
    return render_grounded_document(task_input, decision=decision, confidence=confidence)


def _paragraphs(document: ContentDocument) -> tuple[str, ...]:
    return tuple(block.text for block in document.blocks if isinstance(block, ParagraphBlock))


# --- the projection itself -----------------------------------------------------------


def test_every_paragraph_is_a_measured_claim() -> None:
    """I1 on the presentation side: no sentence in the body that the worker did not measure.

    The lead paragraph is the measured count line (block 0, pinned by the answer-first
    test); everything after it must be a ``Finding.claim`` verbatim.
    """
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Индексация не ограничена", "risk", _evidence(_QUOTE_RISK)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    claims = {finding.claim for finding in measured.findings}
    for text in _paragraphs(document)[1:]:
        # ``[n]`` is chrome the renderer appends; the sentence itself is the claim.
        assert text.split(" [")[0] in claims


def test_every_citation_quote_is_the_measured_quote_verbatim() -> None:
    """I3: the citation is copied, not paraphrased — a client may check it by substring."""
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Индексация не ограничена", "risk", _evidence(_QUOTE_RISK)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert {citation.quote for citation in document.meta.citations} == {_QUOTE_FACT, _QUOTE_RISK}


def test_citations_point_at_the_attachment_the_worker_read() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured))

    assert document is not None
    citation = document.meta.citations[0]
    assert citation.source_id == str(_ATTACHMENT_ID)
    assert citation.page == 1
    assert citation.anchor == "page_location"


def test_citation_without_a_page_is_a_char_location_anchor() -> None:
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT, page=None)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert document.meta.citations[0].anchor == "char_location"
    assert document.meta.citations[0].page is None


def test_markers_number_distinct_evidence_not_distinct_findings() -> None:
    """Two findings citing the same quote share one ``[n]``; the footer must not duplicate it."""
    shared = _evidence(_QUOTE_FACT)
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", shared),
        _finding("Срок договора подтверждён", "fact", shared),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert len(document.meta.citations) == 1
    paragraphs = _paragraphs(document)
    assert all(text.endswith("[1]") for text in paragraphs[1:])


def test_marker_numbers_follow_the_source_chip_not_the_quote() -> None:
    """``[n]`` indexes ``meta.source_refs`` (one chip per file), not the quote list.

    Two measured quotes from one attachment share ``[1]``. Numbering them ``[2]`` minted
    a marker past the single declared source, and ``align_formatter_meta`` strips it as
    dangling — the claim then lost its anchor on screen (P4 / live N3). The citation
    list still carries both quotes, so the source panel keeps the evidence.
    """
    measured = _measured(
        _finding("Первый факт", "fact", _evidence(_QUOTE_FACT)),
        _finding("Второй факт", "fact", _evidence(_QUOTE_RISK)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    paragraphs = _paragraphs(document)
    assert paragraphs[1].endswith("[1]")
    assert paragraphs[2].endswith("[1]")
    assert len(document.meta.source_refs) == 1
    assert [citation.quote for citation in document.meta.citations] == [_QUOTE_FACT, _QUOTE_RISK]


def test_distinct_attachments_get_distinct_chip_numbers() -> None:
    """Two files are two chips: the second attachment must number ``[2]``."""
    other = uuid4()
    measured = _measured(
        _finding("Первый факт", "fact", _evidence(_QUOTE_FACT)),
        _finding("Второй факт", "fact", _evidence(_QUOTE_RISK, attachment_id=other)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    paragraphs = _paragraphs(document)
    assert paragraphs[1].endswith("[1]")
    assert paragraphs[2].endswith("[2]")
    assert len(document.meta.source_refs) == 2


# --- shape-aware projection: the worker's own form must be renderable ------------------


def test_prose_shape_renders_paragraphs_without_section_chrome() -> None:
    """``prose`` = paragraphs only. Headings here would be the chrome the shape forbids."""
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Индексация не ограничена", "risk", _evidence(_QUOTE_RISK)),
    )

    document = _render(_task(worker_result=measured, shape="prose"))

    assert document is not None
    assert not any(isinstance(block, HeadingBlock) for block in document.blocks)
    assert len(_paragraphs(document)) == 3  # verdict + two claims


def test_inventory_shape_renders_the_catalogue_as_one_list() -> None:
    """``inventory`` must reach a ``list`` block, or the shape gate fails on its own render."""
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Оплата двумя частями", "fact", _evidence(_QUOTE_UNKNOWN)),
        _finding("Индексация не ограничена", "risk", _evidence(_QUOTE_RISK)),
    )

    document = _render(_task(worker_result=measured, shape="inventory"))

    assert document is not None
    lists = [block for block in document.blocks if block.type == "list"]
    assert len(lists) == 1
    assert lists[0].style == "unordered"
    assert [item.text.split(" [")[0] for item in lists[0].items] == [
        "Срок договора — одиннадцать месяцев",
        "Оплата двумя частями",
    ]
    # Non-catalogue kinds keep their measured section.
    assert any(block.type == "heading" and block.text == "Риски" for block in document.blocks)


def test_coverage_chrome_cannot_satisfy_the_analysis_shape() -> None:
    """A two-fact document is not a two-section analysis; the verdict line must not count.

    Before 2026-11-21 the titled coverage callout was the second "section", so this
    document passed ``document_analysis`` while containing one heading and no structure.
    """
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Оплата двумя частями", "fact", _evidence(_QUOTE_UNKNOWN)),
    )

    document = _render(_task(worker_result=measured, shape="document_analysis"))

    assert document is not None
    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=measured,
        shape="document_analysis",
        task_kind="knowledge_request",
    )
    assert verdict.satisfied is False
    assert verdict.reason == "analysis_sections_missing"


# --- structure: measured kinds are the sections ---------------------------------------


def test_sections_follow_the_measured_kind_not_the_input_order() -> None:
    measured = _measured(
        _finding("Рекомендация", "recommendation", _evidence(_QUOTE_UNKNOWN)),
        _finding("Риск", "risk", _evidence(_QUOTE_RISK)),
        _finding("Факт", "fact", _evidence(_QUOTE_FACT)),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    headings = tuple(block.text for block in document.blocks if isinstance(block, HeadingBlock))
    assert headings == ("Факты", "Риски", "Рекомендации")
    assert [finding.kind for finding in iter_findings(measured)] == ["fact", "risk", "recommendation"]


def test_document_opens_with_the_measured_verdict_not_chrome() -> None:
    """Answer-first: the first block orients in one line, and it is not section chrome.

    Regression (2026-11-21): a *titled* coverage callout sat first. Besides reading as
    a form letter, a titled callout counts as a section in
    ``GroundedAnswerPolicy._section_count`` — so a two-fact document passed
    ``document_analysis`` on its own coverage note. The verdict is a paragraph.
    """
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured))

    assert document is not None
    first = document.blocks[0]
    assert isinstance(first, ParagraphBlock)
    # P7 (owner 2026-12-06): a full read has no limit to report, so no "4 из 4" sentence.
    assert first.text == "Подтверждённых пунктов: 1."


def test_a_partial_page_read_shows_the_measured_ratio() -> None:
    """P7: a paginated source read only in part says how many pages — from the measurement."""
    finding = _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT))
    measured = WorkerResult(
        status="success",
        findings=(finding,),
        read_complete=False,
        coverage=Coverage(
            unit_kind="page",
            units_total=10,
            units_read=3,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    verdict = document.blocks[0]
    assert isinstance(verdict, ParagraphBlock)
    assert "Прочитано: 3 из 10 страниц." in verdict.text


def test_a_partial_docx_read_is_a_sentence_not_a_ratio() -> None:
    """P7: a docx has no pages, so the line describes the limit without inventing numbers."""
    finding = _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT))
    measured = WorkerResult(
        status="success",
        findings=(finding,),
        read_complete=False,
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=12,
            units_read=3,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    verdict = document.blocks[0]
    assert isinstance(verdict, ParagraphBlock)
    assert "Просмотрена часть документа." in verdict.text
    assert "12" not in verdict.text, "the paragraph count must never dress as a page limit"


def test_a_turn_without_a_source_measurement_paints_no_coverage() -> None:
    """P7 rule 3: no worker result ⇒ no source ⇒ no read limit to report.

    The greeting / identity / no-source path never reaches this renderer, and the guard
    here is that the renderer itself has nothing to say without a measurement.
    """
    assert _render(_task(worker_result=None)) is None


def test_value_grounded_answer_carries_no_count_metric() -> None:
    """P4: a field answer opens with values, not with an internal "N of M" bookkeeping line."""
    finding = Finding(
        claim="Стороны: Заказчик: ООО «Ромашка»",
        kind="fact",
        evidence=(_evidence(_QUOTE_FACT),),
        requirement_ids=("parties",),
    )
    measured = _measured(finding)

    document = _render(_task(worker_result=measured))

    assert document is not None
    joined = "\n".join(_paragraphs(document))
    assert "Подтверждённых пунктов" not in joined
    assert "Пунктов с дословным подтверждением" not in joined
    assert "Прочитано" not in joined
    assert joined.splitlines()[0] == "Стороны: Заказчик: ООО «Ромашка» [1]"


def test_rendering_is_deterministic_for_the_same_measurement() -> None:
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Индексация не ограничена", "risk", _evidence(_QUOTE_RISK)),
    )
    task_input = _task(worker_result=measured)

    assert _render(task_input) == _render(task_input)


# --- gaps: a partial answer names what it could not cover ------------------------------


def test_partial_renders_missing_reasons_and_asks_for_review() -> None:
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        status="partial",
        missing=("pages_3_4_unread",),
    )

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert document.meta.requires_review is True
    bodies = [block.body for block in document.blocks if block.type == "callout"]
    assert any("pages_3_4_unread" in body for body in bodies)


def test_success_does_not_require_review_when_the_turn_does_not() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert document.meta.requires_review is False


# --- fail-open boundaries: "not this path", never a blank document --------------------


def test_no_measurement_renders_nothing() -> None:
    """A template turn must not get an invented body; the caller picks another path."""
    assert _render(_task(worker_result=None)) is None


def test_refusal_renders_nothing_rather_than_an_empty_document() -> None:
    """A refusal is answered by the refusal path; an empty document would look like a bug."""
    refused = WorkerResult(
        status="no_evidence",
        findings=(),
        missing=("evidence_quotes_not_verbatim",),
        coverage=Coverage(
            unit_kind="page",
            units_total=4,
            units_read=4,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )

    assert _render(_task(worker_result=refused, missing=("evidence_quotes_not_verbatim",))) is None


# --- locale and labels ---------------------------------------------------------------


def test_source_label_comes_from_the_turn_fence() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured, untrusted_context=_fence(_ATTACHMENT_ID, "dogovor.pdf")))

    assert document is not None
    assert document.meta.citations[0].source_ref == "dogovor.pdf"
    assert document.meta.source_refs == ("dogovor.pdf",)


def test_source_label_is_never_an_internal_attachment_id() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured))

    assert document is not None
    assert str(_ATTACHMENT_ID) not in document.meta.citations[0].source_ref


def test_document_locale_follows_the_turn_pin() -> None:
    measured = _measured(_finding("The contract term is eleven months", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured, locale="en-US"))

    assert document is not None
    assert document.locale == "en-US"
    headings = tuple(block.text for block in document.blocks if isinstance(block, HeadingBlock))
    assert headings == ("Facts",)


def test_measured_confidence_is_not_inflated_by_the_pipeline_floor() -> None:
    """030 п.4: the number is the reader's measurement, not a presentation choice."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured), confidence=0.11)

    assert document is not None
    assert document.meta.confidence == 0.11


# --- every measured finding must reach a block (F3) -------------------------------------


def test_kind_order_covers_every_declared_finding_kind() -> None:
    """The renderer's order and ``Finding.kind`` are one closed vocabulary.

    ``Finding.kind`` is a ``Literal``; a sixth kind added there without a row in
    ``_KIND_ORDER`` would be silently unrendered. This test fails first.
    """
    from typing import get_args

    declared = set(get_args(Finding.model_fields["kind"].annotation))
    rendered = {kind for kind, _label, _icon in grounded_render._KIND_ORDER}
    assert rendered == declared


def test_the_verdict_line_alone_is_not_a_rendered_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F3: the verdict paragraph used to satisfy the "has content" guard by itself.

    Mutation: check ``blocks`` (verdict + content) instead of ``content_blocks`` and this
    returns a document that carries only chrome — no claim.
    """
    monkeypatch.setattr(grounded_render, "_KIND_ORDER", ())
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    assert _render(_task(worker_result=measured)) is None


def test_a_finding_the_renderer_cannot_place_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F3: a kind missing from the order is a lost finding, not a shorter answer (I1).

    Two findings, one of each kind: the ``fact`` renders prose (so the "has content" guard
    is satisfied), the ``gap`` has no row and is silently dropped. Only the count guard can
    see that, which is why the document must be ``None`` — a shorter answer claiming to be
    the measured one is a lost finding.
    """
    monkeypatch.setattr(
        grounded_render,
        "_KIND_ORDER",
        tuple(row for row in grounded_render._KIND_ORDER if row[0] != "gap"),
    )
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        _finding("Срок возврата не указан", "gap", _evidence(_QUOTE_GAP)),
    )

    assert _render(_task(worker_result=measured)) is None


def test_a_section_without_measured_prose_is_not_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F3, second guard: chrome blocks (a heading) must not satisfy the "has content" check.

    Two independent guards protect I1 here: every measured finding must reach a block
    (counted) and that block must carry prose (paragraph/list). The count guard cannot see
    a future renderer that emits a heading per kind and drops the claims, so the content
    guard gets its own minimal pin: findings all "placed", blocks are headings only.
    """
    monkeypatch.setattr(
        grounded_render,
        "_kind_blocks",
        lambda findings, **_kwargs: [HeadingBlock(level=2, text="Только заголовок")],
    )
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    assert _render(_task(worker_result=measured)) is None


# --- no English chrome inside a non-Latin answer (F4) ---------------------------------


def test_a_locale_without_copy_does_not_borrow_english_chrome() -> None:
    """F4: ``_line`` used to fall back to ``en-US``, painting «Facts» inside a Han answer.

    Mutation: restore the ``localized_message("en-US", …)`` retry and both the verdict and
    the section heading come back in English.
    """
    measured = _measured(_finding("合同期限为十一个月", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured, locale="zh-CN"))

    assert document is not None
    body = document.model_dump_json()
    assert "Confirmed findings" not in body
    assert "Facts" not in body
    assert "Read:" not in body
    # The measured claim still reaches the user, without borrowed chrome.
    paragraphs = _paragraphs(document)
    assert "合同期限为十一个月" in paragraphs[0]


def test_a_full_answer_in_a_locale_without_copy_keeps_claims_and_citations() -> None:
    """Q2 rule 2: full (not partial) must not become a refusal just because chrome is absent.

    ``ar`` ships none of the ``grounded_*``/``coverage_*`` keys. The document still has
    to carry the measured claim and its citation — dropping those would lose findings
    (I1) to protect a decoration.
    """
    measured = _measured(_finding("مدة العقد أحد عشر شهرًا", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured, locale="ar-SA"))

    assert document is not None
    assert document.meta.citations[0].quote == _QUOTE_FACT
    assert not any(isinstance(block, HeadingBlock) for block in document.blocks)
    assert not any(block.type == "callout" for block in document.blocks)
    assert "مدة العقد أحد عشر شهرًا" in _paragraphs(document)[0]


def test_a_partial_in_a_locale_without_gap_copy_declines_to_render() -> None:
    """I7: partial without ``grounded_missing_line``/``grounded_partial_title`` is refused.

    Returning claims with no gap callout would show a partial answer as if it covered the
    whole source — the silent skip I7 forbids. ``None`` hands the turn to the normal
    path (deterministic writer / honest refusal) instead of borrowing English (F4).
    """
    measured = _measured(
        _finding("合同期限为十一个月", "fact", _evidence(_QUOTE_FACT)),
        status="partial",
        missing=("pages_3_4_unread",),
    )

    assert _render(_task(worker_result=measured, locale="zh-CN")) is None


@pytest.mark.parametrize("locale", ("de-DE", "fr-FR", "es-ES", "uk-UA", "be-BY", "kk-KZ"))
def test_a_partial_never_borrows_the_script_family_gap_copy(locale: str) -> None:
    """The family chain (Latin→en, Cyrillic→ru) must not resurrect the removed fallback.

    Before ``OWN_LOCALE_ONLY_PREFIXES`` a German partial got "What was missing: …" and a
    Ukrainian one "Чего не хватило: …" — an unreviewed trust line. Now the key is absent,
    so the renderer declines and the normal path owns the turn.
    """
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        status="partial",
        missing=("pages_3_4_unread",),
    )

    assert _render(_task(worker_result=measured, locale=locale)) is None


def test_a_partial_with_the_gap_line_but_no_partial_title_declines_to_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both keys are required: an unlabelled warning callout is not a partial marker.

    No shipped locale has ``grounded_missing_line`` without ``grounded_partial_title``,
    so the copy is narrowed here — the guard must not depend on the catalogue's accident.
    """
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        status="partial",
        missing=("pages_3_4_unread",),
    )

    def only_the_line(key: str, *, locale: str, user_text: str) -> str:
        _ = locale, user_text
        return "Чего не хватило: {items}" if key == "grounded_missing_line" else ""

    monkeypatch.setattr(grounded_render, "_line", only_the_line)

    assert _render(_task(worker_result=measured)) is None


def test_a_partial_in_a_reviewed_locale_still_names_the_gaps() -> None:
    """The strictness above must not cost the locales that do have reviewed trust copy."""
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)),
        status="partial",
        missing=("pages_3_4_unread",),
    )

    document = _render(_task(worker_result=measured, locale="ru-RU"))

    assert document is not None
    callouts = [block for block in document.blocks if block.type == "callout"]
    assert len(callouts) == 1
    assert callouts[0].title == "Ответ неполный: проверено частично"
    assert "pages_3_4_unread" in callouts[0].body


def test_kk_keeps_the_verdict_and_drops_the_section_headings() -> None:
    """``kk`` ships ``grounded_summary_body`` and the four ``coverage_*``, not ``grounded_kind_*``.

    So a full Kazakh answer is *not* the same shape as ``de``/``zh``: the user sees the
    measured verdict (in Kazakh, with coverage numbers) followed by the claim, but no
    section headings. Mutation: whitelist kk into ``OWN_LOCALE_ONLY_PREFIXES``' family
    fallback and the verdict turns English; drop ``grounded_summary_body`` from ``kk`` and
    the verdict disappears.
    """
    measured = _measured(_finding("Договор действует одиннадцать месяцев", "fact", _evidence(_QUOTE_FACT)))

    document = _render(_task(worker_result=measured, locale="kk-KZ"))

    assert document is not None
    assert not any(isinstance(block, HeadingBlock) for block in document.blocks)
    verdict = document.blocks[0]
    assert isinstance(verdict, ParagraphBlock)
    assert verdict.text.startswith("Дәйектелген тармақтар: 1.")
    # P7: full read ⇒ no coverage sentence; kk still renders its own verdict copy.
    assert "Оқылды" not in verdict.text
    assert "Дәл дәйектелген тармақтар" not in verdict.text
    assert _paragraphs(document)[-1] == "Договор действует одиннадцать месяцев [1]"
