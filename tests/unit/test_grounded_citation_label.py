"""F11: a citation chip must not show a slice of the attachment UUID (C13).

``_citation`` fell back to ``…{id[-8:]}`` when the turn's fences carried no filename for
that attachment — an internal identifier fragment the user cannot act on, printed as the
name of the source. The chip now carries the same number as the ``[n]`` marker, localized
from the catalogue, and never a piece of the id.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.grounded_render import (
    _unnamed_source_ref,
    render_grounded_document,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_ATTACHMENT_ID = uuid4()
_QUOTE = "Договор заключён на одиннадцать месяцев с даты подписания."


def _task(locale: str, worker_result: WorkerResult) -> FormatterInput:
    return FormatterInput(
        task_id="t-citation-label",
        context_packet=ContextPacket(
            task_id="t-citation-label",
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
        ),
        worker_summary="черновик",
        worker_result=worker_result,
        response_locale=locale,
    )


def _render(locale: str):
    measured = WorkerResult(
        status="success",
        findings=(
            Finding(
                claim="Срок договора — одиннадцать месяцев",
                kind="fact",
                evidence=(Evidence(attachment_id=_ATTACHMENT_ID, page=1, quote=_QUOTE),),
            ),
        ),
        coverage=Coverage(
            unit_kind="page",
            units_total=2,
            units_read=2,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    task_input = _task(locale, measured)
    decision = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind=task_input.context_packet.task_kind,
        grounding="required",
        response_shape=task_input.context_packet.response_shape,
        missing=(),
    )
    return render_grounded_document(task_input, decision=decision, confidence=0.9)


def test_an_unnamed_source_gets_the_localized_neutral_label() -> None:
    document = _render("ru-RU")

    assert document is not None
    refs = [citation.source_ref for citation in document.meta.citations]
    assert refs == ["файл №1"]
    assert str(_ATTACHMENT_ID)[-8:] not in " ".join(refs)


def test_the_chip_number_is_the_same_number_as_the_marker() -> None:
    """The chip is useless unless it points at the ``[n]`` the claim already carries."""
    document = _render("ru-RU")

    assert document is not None
    assert document.meta.citations[0].source_ref.endswith("1")
    body = " ".join(str(getattr(block, "text", "")) for block in document.blocks)
    assert "[1]" in body


def test_a_locale_without_the_key_gets_a_script_neutral_number() -> None:
    """No English fallback inside another script (F4): the number needs no translation."""
    assert _unnamed_source_ref(locale="zh-CN", user_text="", number=2) == "№2"
