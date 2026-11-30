"""GroundedAnswerPolicy — what a measured worker may become (I1/I2/I11).

The policy sits between ``WorkerResult`` and the single writer: it does not re-check
what the measurement already enforces, it decides what the renderer is allowed to do
with that measurement. Each branch here is a defect that was live before the A-series:

* a refusal rendered as an empty document (no ``missing[]`` → user sees nothing);
* a "grounded" shape built over zero findings (a table with no evidence behind it);
* ``success`` published while the requirement list was only half covered;
* shape acceptance by heading count instead of evidence.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    KeyValueBlock,
    KeyValueItem,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy


def _coverage(
    *,
    findings: int,
    requirements_total: int = 0,
    requirements_met: int = 0,
) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=4,
        units_read=4,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=requirements_total,
        requirements_met=requirements_met,
    )


def _finding() -> Finding:
    return Finding(
        claim="Срок хранения не указан",
        kind="gap",
        evidence=(Evidence(attachment_id=uuid4(), page=1, quote="Срок хранения в договоре не указан."),),
    )


def _anchored(*, status: str = "success", requirements: tuple[int, int] = (0, 0)) -> WorkerResult:
    total, met = requirements
    return WorkerResult(
        status=status,  # type: ignore[arg-type]
        findings=(_finding(),),
        missing=("pages_3_4_unread",) if status == "partial" else (),
        coverage=_coverage(findings=1, requirements_total=total, requirements_met=met),
    )


def _document(*blocks: object) -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=tuple(blocks),  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.5),
    )


# --- decide: the measured record is absent or negative -------------------------------


def test_required_grounding_without_a_measurement_is_not_renderable() -> None:
    decision = GroundedAnswerPolicy.decide(
        worker_result=None,
        task_kind="knowledge_request",
        grounding="required",
    )

    assert decision.renderable is False
    assert decision.outcome == "no_source"
    assert decision.reason == "grounding_required_unmeasured"


def test_optional_turn_without_a_measurement_is_also_not_renderable() -> None:
    """A template turn has no worker; the Formatter must not invent a document from nothing."""
    decision = GroundedAnswerPolicy.decide(
        worker_result=None,
        task_kind="social_conversation",
        grounding="optional",
    )

    assert decision.renderable is False
    assert decision.outcome == "no_source"
    assert decision.reason == "worker_not_measured"


def test_a_failed_worker_reports_its_own_reasons() -> None:
    failed = WorkerResult(
        status="failure",
        missing=("provider_timeout",),
        coverage=_coverage(findings=0),
    )

    decision = GroundedAnswerPolicy.decide(worker_result=failed, task_kind="knowledge_request")

    assert decision.renderable is False
    assert decision.outcome == "no_source"
    assert decision.reason == "worker_failed"
    assert decision.missing == ("provider_timeout",)


def test_refusal_carries_its_reasons_and_is_not_renderable() -> None:
    refused = WorkerResult(
        status="no_evidence",
        missing=("evidence_quotes_not_verbatim",),
        coverage=_coverage(findings=0),
    )

    decision = GroundedAnswerPolicy.decide(worker_result=refused, task_kind="knowledge_request")

    assert decision.renderable is False
    assert decision.outcome == "refusal"
    assert decision.reason == "no_evidence"
    assert decision.missing == ("evidence_quotes_not_verbatim",)


def test_a_refusal_without_reasons_fails_closed_even_if_constructed_around_the_validator() -> None:
    """``WorkerResult`` refuses this at construction; the policy must not trust the type alone."""
    broken = WorkerResult.model_construct(
        status="needs_clarification",
        findings=(),
        missing=(),
        coverage=_coverage(findings=0),
    )

    decision = GroundedAnswerPolicy.decide(worker_result=broken, task_kind="knowledge_request")

    assert decision.renderable is False
    assert decision.outcome == "refusal"
    assert decision.reason == "refusal_missing_unstated"


def test_grounded_shape_over_no_findings_is_a_refusal_not_an_empty_answer() -> None:
    partial = WorkerResult(
        status="partial",
        missing=("table_cells_unread",),
        coverage=_coverage(findings=0),
    )

    decision = GroundedAnswerPolicy.decide(
        worker_result=partial,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="comparison_table",
    )

    assert decision.renderable is False
    assert decision.outcome == "refusal"
    assert decision.reason == "grounding_required_no_findings"
    assert decision.missing == ("table_cells_unread",)


def test_optional_turn_without_findings_has_nothing_to_render() -> None:
    partial = WorkerResult(
        status="partial",
        missing=("no_cells_read",),
        coverage=_coverage(findings=0),
    )

    decision = GroundedAnswerPolicy.decide(
        worker_result=partial,
        task_kind="knowledge_request",
        grounding="optional",
        response_shape="document_analysis",
    )

    assert decision.renderable is False
    assert decision.outcome == "no_source"
    assert decision.reason == "no_findings"


# --- decide: what may actually be published -------------------------------------------


def test_anchored_success_with_full_coverage_is_grounded() -> None:
    decision = GroundedAnswerPolicy.decide(
        worker_result=_anchored(),
        task_kind="knowledge_request",
        grounding="required",
    )

    assert decision.renderable is True
    assert decision.outcome == "grounded"
    assert decision.reason == "findings_present"


def test_anchored_partial_runs_as_partial_not_as_success() -> None:
    decision = GroundedAnswerPolicy.decide(
        worker_result=_anchored(status="partial"),
        task_kind="knowledge_request",
    )

    assert decision.renderable is True
    assert decision.outcome == "partial"
    assert decision.reason == "worker_partial"


def test_anchored_success_with_unmet_requirements_is_downgraded_to_partial() -> None:
    """``requirements_met < requirements_total`` is not a quieter success (SPEC-001 §5)."""
    decision = GroundedAnswerPolicy.decide(
        worker_result=_anchored(requirements=(2, 1)),
        task_kind="knowledge_request",
    )

    assert decision.renderable is True
    assert decision.outcome == "partial"
    assert decision.reason == "requirements_unmet"


def test_mutation_removing_findings_makes_the_same_turn_unrenderable() -> None:
    """The decision is derived from findings, not from status or confidence."""
    measured = _anchored()
    before = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
    )
    assert before.renderable is True

    mutated = measured.model_copy(update={"findings": ()})
    after = GroundedAnswerPolicy.decide(
        worker_result=mutated,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
    )

    assert after.renderable is False
    assert after.outcome == "refusal"


# --- validate_shape: evidence-based acceptance ----------------------------------------


def test_auto_shape_has_no_layout_to_satisfy() -> None:
    verdict = GroundedAnswerPolicy.validate_shape(
        _document(ParagraphBlock(text="Просто текст.")),
        worker_result=None,
        shape="auto",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "not_applicable"


def test_bodyless_kind_is_not_judged_by_a_document_shape() -> None:
    verdict = GroundedAnswerPolicy.validate_shape(
        _document(ParagraphBlock(text="Привет!")),
        worker_result=None,
        shape="document_analysis",
        task_kind="social_conversation",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "not_applicable"


def test_partial_without_missing_reasons_is_rejected() -> None:
    decision = GroundedAnswerPolicy.decide(worker_result=_anchored(status="partial"), task_kind="knowledge_request")

    verdict = GroundedAnswerPolicy.validate_shape(
        _document(HeadingBlock(text="Срок хранения")),
        worker_result=_anchored(status="partial"),
        shape="document_analysis",
        task_kind="knowledge_request",
        decision=decision.model_copy(update={"missing": ()}),
    )

    assert verdict.satisfied is False
    assert verdict.reason == "missing_unstated"


def test_partial_with_reasons_but_no_body_is_rejected() -> None:
    verdict = GroundedAnswerPolicy.validate_shape(
        _document(),
        worker_result=_anchored(status="partial"),
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is False
    assert verdict.reason == "refusal_body_missing"


def test_partial_with_reasons_and_a_body_is_accepted() -> None:
    verdict = GroundedAnswerPolicy.validate_shape(
        _document(HeadingBlock(text="Срок хранения")),
        worker_result=_anchored(status="partial"),
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "ok"


def test_document_analysis_is_accepted_by_sections_not_by_heading_count() -> None:
    """A kv panel is a section. Pinning this keeps ``analysis_too_few_headings`` a diagnostic."""
    document = _document(
        HeadingBlock(text="Условия"),
        KeyValueBlock(items=(KeyValueItem(label="Срок", value="Не указан"),)),
    )

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=_anchored(),
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "ok"


def test_document_analysis_without_two_sections_is_rejected() -> None:
    document = _document(HeadingBlock(text="Условия"))

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=_anchored(),
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is False
    assert verdict.reason == "analysis_sections_missing"


def test_a_titled_callout_counts_as_a_section() -> None:
    document = _document(
        HeadingBlock(text="Условия"),
        CalloutBlock(title="Риск", body="Срок не указан, исполнение не ограничено."),
    )

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=_anchored(),
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True


def test_shape_requires_evidence_behind_the_worker_result() -> None:
    """A layout can be perfect and still be ungrounded; evidence is checked first."""
    partial = WorkerResult(
        status="partial",
        missing=("no_cells_read",),
        coverage=_coverage(findings=0),
    )
    document = _document(
        HeadingBlock(text="Сравнение"),
        TableBlock(
            columns=("Параметр", "А", "Б"),
            rows=(("Срок", "1 год", "2 года"), ("Цена", "100", "200")),
        ),
    )

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=partial.model_copy(update={"status": "success"}),
        shape="comparison_table",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is False
    assert verdict.reason == "evidence_missing"


def test_comparison_table_is_accepted_when_the_table_is_wide_and_long_enough() -> None:
    document = _document(
        TableBlock(
            columns=("Параметр", "А", "Б"),
            rows=(("Срок", "1 год", "2 года"), ("Цена", "100", "200")),
        )
    )

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=_anchored(),
        shape="comparison_table",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "ok"


def test_a_narrow_comparison_table_is_rejected_with_the_recipe_reason() -> None:
    document = _document(TableBlock(columns=("Параметр", "А"), rows=(("Срок", "1 год"),)))

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=_anchored(),
        shape="comparison_table",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is False
    assert verdict.reason == "table_too_narrow"


def test_the_verdict_reports_the_requested_shape() -> None:
    verdict = GroundedAnswerPolicy.validate_shape(
        _document(ParagraphBlock(text="Текст.")),
        worker_result=_anchored(),
        shape="prose",
        task_kind="knowledge_request",
    )

    assert verdict.shape == "prose"
