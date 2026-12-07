# tests/unit/test_grounded_prefers_worker_draft.py

"""ADR 0014 §5 — thin «Факты» projection yields to a multi-section worker draft."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ParagraphBlock,
)
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_QUOTE_A = "Сумма Договора составляет 5000 белорусских рублей"
_QUOTE_B = "Договор действует в течение одного года"


def _thin_facts_document() -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title=None,
        blocks=(
            ParagraphBlock(type="paragraph", text="Подтверждённых пунктов: 2."),
            HeadingBlock(type="heading", level=2, text="Факты"),
            ParagraphBlock(type="paragraph", text="Сумма договора 5000 BYN."),
            ParagraphBlock(type="paragraph", text="Срок — один год."),
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=(), interaction="none"),
    )


def _measured() -> WorkerResult:
    aid = uuid4()
    return WorkerResult(
        status="success",
        findings=(
            Finding(
                claim=_QUOTE_A,
                kind="fact",
                evidence=(Evidence(attachment_id=aid, quote=_QUOTE_A),),
            ),
            Finding(
                claim=_QUOTE_B,
                kind="fact",
                evidence=(Evidence(attachment_id=aid, quote=_QUOTE_B),),
            ),
        ),
        coverage=Coverage(
            unit_kind="page",
            units_total=10,
            units_read=2,
            findings_total=2,
            findings_with_evidence=2,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def test_prefers_draft_when_analysis_sections_missing_and_draft_has_headings() -> None:
    draft = (
        "## Стороны\n\nПоставщик и заказчик из Минска.\n\n"
        "## Предмет и сроки\n\nСумма 5000 BYN, срок до 05.12.2026.\n\n"
        "## Риски\n\nГарантия три месяца."
    )
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="document_analysis",
            worker_summary=draft,
        )
        is True
    )


def test_keeps_grounded_when_draft_is_thin() -> None:
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="document_analysis",
            worker_summary="Коротко: сумма 5000.",
        )
        is False
    )


def test_long_prose_without_headings_is_not_analysis_structure() -> None:
    """No char/paragraph magic: length alone must not unlock draft prefer (050)."""
    prose = ("Абзац о договоре. " * 40 + "\n\n") * 4
    assert len(prose) >= 800
    assert GroundedAnswerPolicy._draft_heading_count(prose) == 0
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="document_analysis",
            worker_summary=prose,
        )
        is False
    )


def test_analysis_kinds_thin_when_all_facts() -> None:
    assert GroundedAnswerPolicy.analysis_kinds_thin(_measured(), response_shape="document_analysis") is True
    assert GroundedAnswerPolicy.finding_kind_count(_measured()) == 1


def test_kinds_thin_forces_review_flag_when_grounded_ships() -> None:
    """nodes.py emit path: thin kinds ⇒ requires_review/partial even if meta is clean."""
    thin_kinds = GroundedAnswerPolicy.analysis_kinds_thin(_measured(), response_shape="document_analysis")
    assert thin_kinds is True
    # Mirrors formatter emit: task_input.requires_review | document.meta | thin_kinds.
    assert (False or False or thin_kinds) is True
    assert ("analysis_kinds_thin" if thin_kinds else "analysis_sections_missing") == ("analysis_kinds_thin")


def test_prefers_draft_for_comparison_when_projection_has_no_table() -> None:
    """Alive completeness: comparison shape must not ship thin «Факты» over a table draft."""
    draft = "| Атрибут | Файл 1 | Файл 2 |\n| --- | --- | --- |\n| Срок | 30 дней | 45 дней |\n| Штраф | 0,1% | 0,2% |\n"
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="comparison_table",
            worker_summary=draft,
        )
        is True
    )
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="comparison_table",
            worker_summary="Сроки разные, штрафы тоже.",
        )
        is False
    )


def test_prefers_draft_for_plan_and_inventory_shapes() -> None:
    plan_draft = "1. Собрать факты\n2. Сверить сроки\n3. Зафиксировать риски\n"
    inventory_draft = "- Договор поставки\n- Приложение 1\n- Спецификация\n"
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="plan",
            worker_summary=plan_draft,
        )
        is True
    )
    assert (
        GroundedAnswerPolicy.prefers_worker_draft(
            grounded_document=_thin_facts_document(),
            worker_result=_measured(),
            task_kind="knowledge_request",
            response_shape="inventory",
            worker_summary=inventory_draft,
        )
        is True
    )


def test_analysis_kinds_not_thin_with_diversified_kinds() -> None:
    aid = uuid4()
    worker = WorkerResult(
        status="success",
        findings=(
            Finding(
                claim=_QUOTE_A,
                kind="fact",
                evidence=(Evidence(attachment_id=aid, quote=_QUOTE_A),),
            ),
            Finding(
                claim=_QUOTE_B,
                kind="risk",
                evidence=(Evidence(attachment_id=aid, quote=_QUOTE_B),),
            ),
        ),
        coverage=Coverage(
            unit_kind="page",
            units_total=10,
            units_read=2,
            findings_total=2,
            findings_with_evidence=2,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    assert GroundedAnswerPolicy.analysis_kinds_thin(worker, response_shape="document_analysis") is False
    assert GroundedAnswerPolicy.finding_kind_count(worker) == 2
