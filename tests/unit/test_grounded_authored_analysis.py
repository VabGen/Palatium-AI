"""Authored draft (ADR-0014 §7): the draft is the answer, findings are its anchors.

Two properties are pinned here, because they are the difference between a live answer
and a list of quotes:

* the worker draft is the answer on every worker-owned turn — any shape, any number of
  sections — because structure is layout, not authorship (055). The projection is its
  evidence; only a draft that cannot be painted leaves the turn to it.
* ``anchor_draft_source`` places a measured ``[n]`` only where the draft already says the
  supported sentence. It never invents an anchor and never rewrites the prose.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.grounded_render import anchor_draft_source
from palatium_ai.application.agents.formatter.worker_writer import WorkerRenderDecision, render_authored_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_ATTACHMENT = uuid4()
_OTHER_ATTACHMENT = uuid4()

_QUOTE_TERM = "Договор заключён на одиннадцать месяцев"
_QUOTE_INDEX = "Индексация цены не ограничена потолком"
_QUOTE_GAP = "Срок возврата обеспечительного платежа не задан"

_DRAFT = """## Общая оценка

Договор заключён на одиннадцать месяцев. Индексация цены не ограничена потолком.

## Риски

Срок возврата обеспечительного платежа не задан — это пробел.
"""


def _measured(*findings: Finding) -> WorkerResult:
    return WorkerResult(
        status="success",
        findings=findings,
        coverage=Coverage(
            unit_kind="page",
            units_total=9,
            units_read=9,
            findings_total=len(findings),
            findings_with_evidence=len(findings),
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _finding(claim: str, quote: str, *, kind: str = "fact", attachment: object = _ATTACHMENT) -> Finding:
    return Finding(
        claim=claim,
        kind=kind,  # type: ignore[arg-type]
        evidence=(Evidence(attachment_id=attachment, page=1, quote=quote),),  # type: ignore[arg-type]
    )


def _task_input(
    measured: WorkerResult | None,
    *,
    draft: str = _DRAFT,
    shape: str = "document_analysis",
) -> FormatterInput:
    return FormatterInput(
        task_id="task-authored",
        context_packet=ContextPacket(
            task_id="task-authored",
            user_text="сделай полный разбор файла",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            grounding="required",
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="contract",
            response_shape=shape,
        ),
        worker_summary=draft,
        worker_result=measured,
        response_locale="ru-RU",
    )


def _render(
    measured: WorkerResult,
    *,
    draft: str = _DRAFT,
    shape: str = "document_analysis",
) -> WorkerRenderDecision:
    task_input = _task_input(measured, draft=draft, shape=shape)
    decision = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind="knowledge_request",
        grounding="required",
        response_shape=shape,
    )
    assert decision.renderable, decision.reason
    return render_authored_document(task_input, decision=decision, confidence=0.9)


def test_a_structured_draft_outranks_any_projection() -> None:
    """The live defect: two headings in the projection used to keep the quote list."""
    measured = _measured(
        _finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM),
        _finding("Индексация не ограничена", _QUOTE_INDEX, kind="risk"),
    )
    rendered = _render(measured)
    assert rendered.reason == "authored"
    assert rendered.document is not None
    assert rendered.document.meta.citations


def test_a_flat_draft_is_still_the_answer() -> None:
    """Structure is layout, not authorship: one section is an answer, not a demotion."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    for draft in ("Коротко: договор на одиннадцать месяцев.", "## Только один раздел\n\nДоговор на одиннадцать месяцев."):
        rendered = _render(measured, draft=draft)
        assert rendered.reason == "authored", draft
        assert rendered.document is not None


def test_fused_bold_leads_are_read_as_sections() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    draft = "**Оценка:** договор заключён на одиннадцать месяцев. **Риски:** индексация не ограничена верхним пределом."
    assert GroundedAnswerPolicy.draft_section_count(draft) >= 2
    rendered = _render(measured, draft=draft)
    assert rendered.reason == "authored"


def test_every_shape_is_authored_not_only_document_analysis() -> None:
    """A chat-shaped ask over the same file must not ship «Факты / Риски» either."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    for shape in ("document_analysis", "inventory", "prose", "auto"):
        rendered = _render(measured, shape=shape)
        assert rendered.reason == "authored", shape


def test_an_unpaintable_draft_is_left_to_the_projection() -> None:
    """A truncated draft is not an answer: the caller keeps the measured projection."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    rendered = _render(measured, draft="## Оценка\n\nДоговор заключён на одиннадцать меся…")
    assert rendered.reason == "truncated"
    assert rendered.document is None


def test_a_wire_payload_is_unwrapped_to_its_summary_not_painted_as_braces() -> None:
    """JSON from the worker is data: the summary inside it is the answer (C12)."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    rendered = _render(measured, draft='{"summary": "Договор заключён на одиннадцать месяцев.", "findings": []}')
    assert rendered.reason == "authored"
    assert rendered.document is not None
    assert "{" not in "".join(block.text for block in rendered.document.blocks if hasattr(block, "text"))


def test_an_unanchored_answer_is_flagged_not_replaced() -> None:
    """No measured sentence survives in the draft → the draft still answers, marked for review."""
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_GAP))
    rendered = _render(measured, draft="Договор короткий, деталей мало. Рекомендую запросить оригинал.")
    assert rendered.reason == "authored"
    assert rendered.document is not None
    assert rendered.document.meta.citations == ()
    assert rendered.document.meta.requires_review is True


def test_without_evidence_the_draft_is_not_grounded() -> None:
    measured = _measured(_finding("Срок договора — одиннадцать месяцев", _QUOTE_TERM))
    empty = WorkerResult(
        status="no_evidence",
        missing=("файл пуст",),
        coverage=Coverage(
            unit_kind="page",
            units_total=0,
            units_read=0,
            findings_total=0,
            findings_with_evidence=0,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    control = GroundedAnswerPolicy.decide(
        worker_result=measured,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
    )
    assert control.renderable is True
    decision = GroundedAnswerPolicy.decide(
        worker_result=empty,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
    )
    assert decision.renderable is False


def test_a_claim_absent_from_the_draft_gets_no_anchor() -> None:
    measured = _measured(
        _finding(_QUOTE_TERM, _QUOTE_TERM),
        _finding("Выдуманное утверждение", "Текст, которого в разборе нет.", kind="risk"),
    )

    marked, citations = anchor_draft_source(
        _DRAFT,
        _task_input(measured),
        locale="ru-RU",
        user_text="сделай полный разбор файла",
    )

    assert len(citations) == 1
    assert citations[0].quote == _QUOTE_TERM
    assert "[2]" not in marked


def test_the_verbatim_quote_anchors_when_the_claim_is_paraphrased() -> None:
    measured = _measured(_finding("Индексация не ограничена", _QUOTE_INDEX, kind="risk"))

    marked, citations = anchor_draft_source(
        _DRAFT,
        _task_input(measured),
        locale="ru-RU",
        user_text="сделай полный разбор файла",
    )

    assert len(citations) == 1
    assert f"{_QUOTE_INDEX}. [1]" in marked


def test_a_fenced_code_block_is_not_anchored() -> None:
    quote = "print('Сумма 5000')"
    draft = "## Пример\n\n```python\nprint('Сумма 5000')\n```\n\n## Итог\n\nСумма договора 5000."
    measured = _measured(_finding(quote, quote))

    marked, citations = anchor_draft_source(
        draft,
        _task_input(measured, draft=draft),
        locale="ru-RU",
        user_text="разбери файл",
    )

    assert citations == ()
    assert marked == draft


def test_quotes_from_one_source_share_the_inline_number() -> None:
    measured = _measured(
        _finding(_QUOTE_TERM, _QUOTE_TERM),
        _finding(_QUOTE_GAP, _QUOTE_GAP, kind="gap"),
    )

    marked, citations = anchor_draft_source(
        _DRAFT,
        _task_input(measured),
        locale="ru-RU",
        user_text="сделай полный разбор файла",
    )

    assert "[1]" in marked
    assert "[2]" not in marked
    assert len(citations) == 2
    assert {citation.source_ref for citation in citations} == {"файл №1"}
    assert all(citation.source_id == str(_ATTACHMENT) for citation in citations)


def test_a_second_source_gets_the_next_number() -> None:
    measured = _measured(
        _finding(_QUOTE_TERM, _QUOTE_TERM),
        _finding(
            _QUOTE_GAP,
            _QUOTE_GAP,
            kind="gap",
            attachment=_OTHER_ATTACHMENT,
        ),
    )

    marked, citations = anchor_draft_source(
        _DRAFT,
        _task_input(measured),
        locale="ru-RU",
        user_text="сделай полный разбор файла",
    )

    assert "[1]" in marked
    assert "[2]" in marked
    assert {citation.source_ref for citation in citations} == {"файл №1", "файл №2"}
