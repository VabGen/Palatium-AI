"""Golden: «сделай полный разбор файла» ships the analysis, not its quote list.

The live defect (2026-12-01): the Researcher streamed a four-section review of the
contract, then the final ``result`` replaced it with «Подтверждённых пунктов: 3» and two
verbatim facts. ``document_analysis`` is *authored* (I11) — the draft is the answer the
user asked for, the measured findings are its evidence, and a projection of quotes must
never outrank it. This golden pins that order on the worker-owned path.
"""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import MagicMock
from uuid import uuid4

from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.researcher import ResearcherTaskResult
from palatium_ai.domain.content.content_document import CalloutBlock, HeadingBlock, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent

_ATTACHMENT = uuid4()

#: The kind of draft the Researcher streams for a full review: sections, judgement,
#: recommendations — not three bullets. No citation markers in the source: the server
#: adds the measured anchors.
_DRAFT = """## Общая оценка

Перед нами договор оказания услуг между двумя белорусскими компаниями на сумму 5000 BYN.
Цена включает НДС 20%.

## Ключевые условия

Оплата производится в течение 10 банковских дней после подписания акта.
Договор действует один год с даты подписания.

## Риски

Индексация цены не ограничена верхним пределом.
Ответственность исполнителя ограничена суммой договора.

## Рекомендации

Зафиксировать предельный размер индексации в дополнительном соглашении.
"""

_QUOTES = {
    "fact": "Цена Договора включает НДС по ставке 20 процентов.",
    "index": "Индексация стоимости Услуг не ограничена верхним пределом.",
    "recommendation": "Исполнитель вправе индексировать стоимость Услуг.",
}


def _measured() -> WorkerResult:
    return WorkerResult(
        status="success",
        findings=(
            Finding(
                claim="Цена включает НДС 20%",
                kind="fact",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=2, quote=_QUOTES["fact"]),),
            ),
            Finding(
                claim="Индексация цены не ограничена верхним пределом",
                kind="risk",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=4, quote=_QUOTES["index"]),),
            ),
            Finding(
                claim="Зафиксировать предельный размер индексации в дополнительном соглашении",
                kind="recommendation",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=4, quote=_QUOTES["recommendation"]),),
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


def _state(
    measured: WorkerResult, *, shape: str = "document_analysis", user_text: str = "сделай полный разбор файла"
) -> AgentGraphState:
    return cast(
        "AgentGraphState",
        {
            "task_id": "golden-authored",
            "thread_id": "thread-authored",
            "user_text": user_text,
            "response_locale": "ru-RU",
            "routing_intent": EffectiveRoutingIntent(
                task_kind="knowledge_request",
                grounding="required",
                response_shape=shape,
                reasoning="full document analysis",
            ),
            "execution": ResearcherTaskResult(
                task_id="golden-authored",
                agent_role="researcher",
                status="success",
                # Self-reported and wrong on purpose: the document's confidence must come
                # from the coverage measurement, never from the worker's own number.
                confidence=0.01,
                worker_result=measured,
            ),
        },
    )


def _task_input(
    measured: WorkerResult,
    draft: str = _DRAFT,
    *,
    shape: str = "document_analysis",
    user_text: str = "сделай полный разбор файла",
) -> FormatterInput:
    return FormatterInput(
        task_id="golden-authored",
        context_packet=ContextPacket(
            task_id="golden-authored",
            user_text=user_text,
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


def _agent() -> MagicMock:
    agent = MagicMock()
    agent.config.role = "formatter"
    return agent


def _texts(document: Any) -> list[str]:
    return [block.text for block in document.blocks if isinstance(block, HeadingBlock | ParagraphBlock)]


def _render(
    measured: WorkerResult,
    *,
    draft: str = _DRAFT,
    shape: str = "document_analysis",
    user_text: str = "сделай полный разбор файла",
) -> tuple[Any, str]:
    owned = nodes._try_worker_owned_document(
        cast("Any", _agent()),
        _state(measured, shape=shape, user_text=user_text),
        _task_input(measured, draft=draft, shape=shape, user_text=user_text),
    )
    assert owned is not None
    result, answer_path = owned
    assert result.output is not None
    return result, answer_path


def test_a_plain_question_over_the_file_is_answered_not_quoted() -> None:
    """The same defect in chat shape: «что в этом документе?» must not become «Факты / Риски»."""
    measured = _measured()

    result, _path = _render(
        measured,
        draft="Договор оказания услуг на 5000 BYN: цена включает НДС 20%, оплата в течение 10 банковских дней. "
        "Индексация цены не ограничена верхним пределом — это главный риск, рекомендуется согласовать предел.",
        shape="auto",
        user_text="что в этом документе?",
    )

    joined = "\n".join(_texts(result.output))
    assert "Подтверждённых пунктов" not in joined
    assert "Прочитано:" not in joined
    assert "Индексация цены не ограничена верхним пределом" in joined
    assert result.output.meta.citations


def test_a_full_review_is_the_answer_not_a_projection_of_its_quotes() -> None:
    measured = _measured()

    result, answer_path = _render(measured)

    assert answer_path == "worker_writer"
    document = result.output
    texts = _texts(document)
    joined = "\n".join(texts)

    # Every authored section survives — the analysis is not reduced to its findings.
    headings = [block.text for block in document.blocks if isinstance(block, HeadingBlock)]
    assert headings == ["Общая оценка", "Ключевые условия", "Риски", "Рекомендации"]
    assert "договор оказания услуг между двумя белорусскими компаниями" in joined
    assert "Оплата производится в течение 10 банковских дней" in joined
    assert "Ответственность исполнителя ограничена суммой договора" in joined

    # The measurement is the evidence inside that answer, not the answer itself.
    assert {citation.quote for citation in document.meta.citations} == set(_QUOTES.values())
    assert all(citation.source_id == str(_ATTACHMENT) for citation in document.meta.citations)
    anchored = [text for text in texts if "[1]" in text or "[2]" in text or "[3]" in text]
    assert anchored, "a measured claim must carry its [n] anchor inside the draft"

    # No debugging chrome as the opening line, and no replaced-draft signals.
    assert "Подтверждённых пунктов" not in joined
    assert "Прочитано:" not in joined
    assert result.confidence != 0.01


def test_the_analysis_is_grounded_but_never_partial_by_default() -> None:
    measured = _measured()

    result, _path = _render(measured)

    assert result.status == "success"
    assert result.requires_review is False
    assert not any(isinstance(block, CalloutBlock) for block in result.output.blocks)


def test_a_fused_bold_lead_draft_is_still_an_authored_analysis() -> None:
    """The writer often skips ``##`` and labels sections inline — shape, not wording (055)."""
    measured = _measured()
    draft = (
        "**Общая оценка:** Договор оказания услуг заключён на сумму 5000 BYN. "
        "**Ключевые условия:** Оплата производится в течение 10 банковских дней. "
        "**Риски:** Индексация цены не ограничена верхним пределом. "
        "**Рекомендации:** Зафиксировать предельный размер индексации в дополнительном соглашении."
    )

    result, _path = _render(measured, draft=draft)

    headings = [block.text for block in result.output.blocks if isinstance(block, HeadingBlock)]
    assert len(headings) >= 2
    assert "Подтверждённых пунктов" not in "\n".join(_texts(result.output))
