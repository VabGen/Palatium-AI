"""Golden: one realistic document turn is projected from findings, not written by a model.

The fixture is the reported class of turn — a contract analysis with a fact, a risk and a
missing clause. ``render_grounded_document`` has no harness and no prompt: the answer's
sentences are the measured claims and its citations are the measured quotes, so the
golden case pins exactly what the user reads (I1/I3/I11).
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.grounded_render import render_grounded_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content.content_document import ContentDocument, HeadingBlock, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_ATTACHMENT = uuid4()
_QUOTES = {
    "term": "Договор заключён на одиннадцать месяцев с даты подписания.",
    "index": "Индексация не ограничена верхним пределом.",
    "gap": "Срок возврата обеспечительного платежа не указан.",
}


def _worker_result() -> WorkerResult:
    return WorkerResult(
        status="success",
        findings=(
            Finding(
                claim="Срок договора — одиннадцать месяцев",
                kind="fact",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=1, quote=_QUOTES["term"]),),
            ),
            Finding(
                claim="Индексация не ограничена потолком",
                kind="risk",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=4, quote=_QUOTES["index"]),),
            ),
            Finding(
                claim="Срок возврата обеспечительного платежа не задан",
                kind="gap",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=9, quote=_QUOTES["gap"]),),
            ),
        ),
        coverage=Coverage(
            unit_kind="page",
            units_total=9,
            units_read=9,
            findings_total=3,
            findings_with_evidence=3,
            requirements_total=3,
            requirements_met=3,
        ),
    )


def _task_input(measured: WorkerResult) -> FormatterInput:
    return FormatterInput(
        task_id="golden-grounded",
        context_packet=ContextPacket(
            task_id="golden-grounded",
            user_text="проверь договор на риски",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            grounding="required",
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="contract",
            response_shape="document_analysis",
        ),
        worker_result=measured,
        response_locale="ru-RU",
    )


def test_one_grounded_turn_reads_as_the_measured_findings() -> None:
    measured = _worker_result()
    task_input = _task_input(measured)
    decision = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
    )

    document = render_grounded_document(task_input, decision=decision, confidence=0.9)

    assert isinstance(document, ContentDocument)
    assert decision.outcome == "grounded"
    headings = [block.text for block in document.blocks if isinstance(block, HeadingBlock)]
    assert headings == ["Факты", "Риски", "Пробелы в документе"]
    paragraphs = [block.text for block in document.blocks if isinstance(block, ParagraphBlock)]
    # Block 0 is the measured verdict line (answer-first); every claim follows it.
    # P7-1E: two measurements only — the evidence ratio «N of M» is not copy.
    # P7 (2026-12-06): the read is complete, so no coverage sentence is painted at all.
    assert paragraphs[0] == "Подтверждённых пунктов: 3."
    claims = paragraphs[1:]
    assert len(claims) == len(measured.findings), "no finding may be dropped"
    # One chip per *source*, not per quote (P4): the client resolves ``[n]`` against
    # ``source_refs[n-1]``, so three quotes from one attachment share ``[1]`` while the
    # panel still lists all three measured quotes under it.
    assert claims == [finding.claim + " [1]" for finding in measured.findings]
    assert len(document.meta.source_refs) == 1
    assert {citation.quote for citation in document.meta.citations} == set(_QUOTES.values())
    assert all(citation.source_id == str(_ATTACHMENT) for citation in document.meta.citations)


def test_the_gate_accepts_the_projected_document_for_the_requested_shape() -> None:
    """The same measurement satisfies the evidence gate without counting headings."""
    measured = _worker_result()
    document = render_grounded_document(
        _task_input(measured),
        decision=GroundedAnswerPolicy.decide(worker_result=measured, task_kind="knowledge_request", grounding="required"),
        confidence=0.9,
    )
    assert document is not None

    verdict = GroundedAnswerPolicy.validate_shape(
        document,
        worker_result=measured,
        shape="document_analysis",
        task_kind="knowledge_request",
    )

    assert verdict.satisfied is True
    assert verdict.reason == "ok"
