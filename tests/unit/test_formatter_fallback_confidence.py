"""F5: an emergency deterministic dump is a degradation, not a confident answer (C10).

``FORMATTER_FAST_PATH_CONFIDENCE = 0.85`` is the *passthrough* number: a short plain
answer Policy decided needs no LLM. The same 0.85 was leaking into ``fallback_document``
— the emit after a failed LLM call — so a broken turn reported a number above the
pipeline threshold (0.7) while its own status was ``partial``.

The cap is ``REVIEW_CONFIDENCE_CAP``; when the turn has a measured worker record, the
measured number is used and the cap only lowers it, never raises it.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.config import (
    FORMATTER_FAST_PATH_CONFIDENCE,
    REVIEW_CONFIDENCE_CAP,
)
from palatium_ai.application.agents.formatter.deterministic import document_from_source_content
from palatium_ai.application.agents.formatter.fallback import fallback_document
from palatium_ai.application.agents.formatter.grounded_render import measured_confidence
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_ATTACHMENT_ID = uuid4()


def _task(*, worker_result: WorkerResult | None = None) -> FormatterInput:
    return FormatterInput(
        task_id="t-fallback-confidence",
        context_packet=ContextPacket(
            task_id="t-fallback-confidence",
            user_text="разбери файл",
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
        ),
        worker_summary="черновик",
        worker_result=worker_result,
        response_locale="ru-RU",
    )


def _measured(*, units_read: int, findings_with_evidence: int) -> WorkerResult:
    finding = Finding(
        claim="Срок договора — одиннадцать месяцев",
        kind="fact",
        evidence=(Evidence(attachment_id=_ATTACHMENT_ID, page=1, quote="Договор заключён на одиннадцать месяцев."),),
    )
    return WorkerResult(
        status="success",
        findings=(finding,),
        missing=(),
        coverage=Coverage(
            unit_kind="page",
            units_total=4,
            units_read=units_read,
            findings_total=1,
            findings_with_evidence=findings_with_evidence,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def test_a_fully_measured_dump_is_capped_at_the_review_confidence() -> None:
    """A perfect measurement still cannot make a degraded emit look confident."""
    measured = _measured(units_read=4, findings_with_evidence=1)
    assert measured_confidence(measured) > REVIEW_CONFIDENCE_CAP

    document = fallback_document(_task(worker_result=measured), {"final_text": "Ответ воркера."})

    assert document is not None
    assert document.meta.confidence == REVIEW_CONFIDENCE_CAP


def test_a_low_measurement_is_kept_and_never_lifted_to_the_pipeline_floor() -> None:
    """The cap lowers the measurement; ``align`` must not raise it back to 0.7."""
    measured = _measured(units_read=1, findings_with_evidence=0)
    expected = measured_confidence(measured)
    assert expected < REVIEW_CONFIDENCE_CAP

    document = fallback_document(_task(worker_result=measured), {"final_text": "Ответ воркера."})

    assert document is not None
    assert document.meta.confidence == expected


def test_an_unmeasured_dump_is_not_reported_as_confident() -> None:
    """No worker record means no measurement — the cap is the honest ceiling."""
    document = fallback_document(_task(), {"final_text": "Ответ воркера."})

    assert document is not None
    assert document.meta.confidence == REVIEW_CONFIDENCE_CAP


def test_the_passthrough_constant_still_governs_the_plain_emit() -> None:
    """F5 keeps 0.85 where it belongs: the sanctioned no-LLM passthrough."""
    document = document_from_source_content("Привет, это короткий ответ.", task_input=_task())

    assert document.meta.confidence == FORMATTER_FAST_PATH_CONFIDENCE
