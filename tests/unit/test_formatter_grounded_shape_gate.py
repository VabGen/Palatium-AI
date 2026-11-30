"""Shape acceptance is grounded: evidence and sections, not a heading count (A4, ADR-0014).

``analysis_too_few_headings`` stays a *layout diagnostic* in ``ShapeRecipePolicy`` (its own
test pins the reason), but it must stop being the acceptance criterion for a turn that
carries a measurement: a kv panel or a titled callout is a section too, and a perfectly
laid-out document over zero findings is not an answer at all.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from palatium_ai.application.agents.formatter.agent import FormatterAgent
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.content import ContentDocument, DocumentMeta
from palatium_ai.domain.content.content_document import (
    HeadingBlock,
    KeyValueBlock,
    KeyValueItem,
    TableBlock,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan


def _coverage(*, findings: int) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=3,
        units_read=3,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _measured(*findings: Finding) -> WorkerResult:
    return WorkerResult(status="success", findings=findings, coverage=_coverage(findings=len(findings)))


def _finding(claim: str = "Срок хранения не указан", kind: str = "gap") -> Finding:
    return Finding(
        claim=claim,
        kind=kind,  # type: ignore[arg-type]
        evidence=(Evidence(attachment_id=uuid4(), page=1, quote="Срок хранения в договоре не указан."),),
    )


def _task(*, shape: str, worker_result: WorkerResult | None, unvalidated: bool = False) -> FormatterInput:
    fields: dict[str, object] = {
        "task_id": "t-shape",
        "context_packet": ContextPacket(
            task_id="t-shape",
            user_text="разбери договор",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="s",
            response_shape=shape,
        ),
        "worker_result": worker_result,
        "response_locale": "ru-RU",
    }
    if unvalidated:
        # A ``success`` with zero findings is unreachable through the port: ``WorkerResult``
        # itself raises (I1). Building the input unvalidated is how the shape gate's
        # defence-in-depth branch gets a regression test at all.
        return FormatterInput.model_construct(**fields)
    return FormatterInput.model_validate(fields)


def _output(document: ContentDocument) -> AgentOutput:
    return AgentOutput(task_id=UUID(int=7), status="success", confidence=document.meta.confidence, output=document)


def _one_heading_and_a_panel() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        blocks=(
            HeadingBlock(text="Условия"),
            KeyValueBlock(
                items=(
                    KeyValueItem(label="Срок", value="Не указан"),
                    KeyValueItem(label="Стороны", value="ООО «А» и ООО «Б»"),
                )
            ),
        ),
        meta=DocumentMeta(confidence=0.6),
    )


def _record_shape(
    shape: str,
    *,
    worker_result: WorkerResult | None,
    document: ContentDocument,
    unvalidated: bool = False,
) -> tuple[int, int]:
    before_ok = agent_metrics.response_shape_count(shape, "satisfied")
    before_bad = agent_metrics.response_shape_count(shape, "mismatch")
    harness = object()
    agent = FormatterAgent(harness, FORMATTER_CONFIG, mode="schema_first")  # type: ignore[arg-type]
    task = _task(shape=shape, worker_result=worker_result, unvalidated=unvalidated)
    agent._record_shape_verdict(task, _output(document))
    return (
        agent_metrics.response_shape_count(shape, "satisfied") - before_ok,
        agent_metrics.response_shape_count(shape, "mismatch") - before_bad,
    )


def test_a_section_panel_satisfies_document_analysis_without_two_headings() -> None:
    """The heading count was a proxy; the measurement is the criterion (A4)."""
    ok, bad = _record_shape("document_analysis", worker_result=_measured(_finding()), document=_one_heading_and_a_panel())

    assert (ok, bad) == (1, 0)


def test_the_layout_reason_stays_a_diagnostic_when_nothing_was_measured() -> None:
    """No measurement → the recipe still reports ``analysis_too_few_headings`` as a metric."""
    ok, bad = _record_shape("document_analysis", worker_result=None, document=_one_heading_and_a_panel())

    assert (ok, bad) == (0, 1)


def test_a_laid_out_document_over_zero_findings_is_a_mismatch() -> None:
    """A perfect layout with no evidence behind it is not an accepted grounded answer."""
    hollow = WorkerResult.model_construct(
        status="success",
        findings=(),
        missing=(),
        coverage=_coverage(findings=0),
    )

    ok, bad = _record_shape(
        "document_analysis",
        worker_result=hollow,
        document=_one_heading_and_a_panel(),
        unvalidated=True,
    )

    assert (ok, bad) == (0, 1)


def test_comparison_table_is_still_verified_by_its_own_width_and_rows() -> None:
    narrow = ContentDocument(
        locale="ru-RU",
        blocks=(TableBlock(columns=("Параметр", "А"), rows=(("Срок", "1 год"),)),),
        meta=DocumentMeta(confidence=0.6),
    )

    ok, bad = _record_shape("comparison_table", worker_result=_measured(_finding()), document=narrow)

    assert (ok, bad) == (0, 1)
