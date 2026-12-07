"""Worker-owned turns render the measured answer, the draft only when it cannot be measured.

``_try_worker_owned_document`` has three deterministic renderers and their order is a
contract. ``document_analysis`` is authored: a structural draft is the answer with the
measured quotes attached as anchors (ADR-0014 §7, ``test_document_analysis_is_authored``).
For every other shape the grounded projection carries measured quotes, so it wins
whenever the policy allows it, and the GFM render is only the fallback for an unmeasured
draft. Pinning the order here is what keeps a later "simplify the fallback" change from
silently publishing the worker's prose without its evidence.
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
from palatium_ai.domain.content.content_document import HeadingBlock, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent

_ATTACHMENT = uuid4()
_QUOTE = "Срок возврата обеспечительного платежа не указан."
_CLAIM = "Срок возврата обеспечительного платежа не задан"


def _measured() -> WorkerResult:
    return WorkerResult(
        status="success",
        findings=(
            Finding(
                claim=_CLAIM,
                kind="gap",
                evidence=(Evidence(attachment_id=_ATTACHMENT, page=3, quote=_QUOTE),),
            ),
        ),
        coverage=Coverage(
            unit_kind="page",
            units_total=5,
            units_read=5,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _state(measured: WorkerResult, *, confidence: float = 0.01) -> AgentGraphState:
    return cast(
        "AgentGraphState",
        {
            "task_id": "task-grounded",
            "thread_id": "thread-grounded",
            "user_text": "проверь договор",
            "response_locale": "ru-RU",
            "routing_intent": EffectiveRoutingIntent(
                task_kind="knowledge_request",
                grounding="required",
                response_shape="document_analysis",
                reasoning="document analysis ask",
            ),
            # ``confidence`` is the self-reported number; the grounded renderer must use the
            # coverage measurement instead, so a wrong value here proves which one it read.
            "execution": ResearcherTaskResult(
                task_id="task-grounded",
                agent_role="researcher",
                status="success",
                confidence=confidence,
                worker_result=measured,
            ),
        },
    )


def _task_input(measured: WorkerResult | None, *, summary: str = "", shape: str = "document_analysis") -> FormatterInput:
    return FormatterInput(
        task_id="task-grounded",
        context_packet=ContextPacket(
            task_id="task-grounded",
            user_text="проверь договор",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            grounding="required",
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="contract",
            response_shape=shape,  # type: ignore[arg-type]
        ),
        worker_summary=summary,
        worker_result=measured,
        response_locale="ru-RU",
    )


def _agent() -> MagicMock:
    agent = MagicMock()
    agent.config.role = "formatter"
    return agent


def _render(
    measured: WorkerResult | None,
    *,
    summary: str = "",
    shape: str = "document_analysis",
    state: AgentGraphState | None = None,
) -> tuple[Any, str]:
    owned = nodes._try_worker_owned_document(
        cast("Any", _agent()),
        state if state is not None else _state(measured),  # type: ignore[arg-type]
        _task_input(measured, summary=summary, shape=shape),
    )
    assert owned is not None
    result, answer_path = owned
    assert result.output is not None
    return result, answer_path


def test_a_paintable_draft_is_the_answer_not_the_projection() -> None:
    """Any worker-owned draft answers the turn; the projection is its evidence (ADR-0014 §7)."""
    measured = _measured()
    summary = f"## Контракт\n\nВозврат не описан. {_QUOTE}"

    result, _path = _render(measured, summary=summary)

    assert result.status == "success"
    document = result.output
    claims = [block.text for block in document.blocks if isinstance(block, ParagraphBlock)]
    assert any("Возврат не описан" in text for text in claims)
    # The measured quote is attached to the answer, not published instead of it.
    assert [citation.quote for citation in document.meta.citations] == [_QUOTE]


def test_an_unanchored_draft_still_answers_but_is_partial() -> None:
    """No measured sentence in the draft → the answer stands, flagged, never swapped (I7)."""
    measured = _measured()

    result, _path = _render(measured, summary="## Контракт\n\nВозврат не описан, но сроки оплаты соблюдены.")

    assert result.status == "partial"
    assert result.requires_review is True
    document = result.output
    assert document.meta.citations == ()
    claims = [block.text for block in document.blocks if isinstance(block, ParagraphBlock)]
    assert any("Возврат не описан" in text for text in claims)


def test_an_unpaintable_draft_falls_back_to_the_measured_projection() -> None:
    """Truncation means the draft cannot be shown; then the measured projection answers."""
    measured = _measured()

    result, _path = _render(measured, summary="## Контракт\n\nВозврат не опис…")

    document = result.output
    claims = [block.text for block in document.blocks if isinstance(block, ParagraphBlock)]
    assert any(text.startswith(_CLAIM) for text in claims)
    headings = [block.text for block in document.blocks if isinstance(block, HeadingBlock)]
    assert headings == ["Пробелы в документе"]


def test_confidence_comes_from_the_measurement_not_the_worker_report() -> None:
    measured = _measured()

    result, _path = _render(measured)

    assert result.confidence != 0.01


def test_an_unmeasured_turn_falls_through_to_the_draft_renderer() -> None:
    """No measurement → the policy forbids projection, and the GFM draft is the fallback."""
    draft = "## Контракт\n\nДоговор заключён на одиннадцать месяцев, возврат не описан.\n"

    result, _path = _render(
        None,
        summary=draft,
        shape="auto",
        state=_state(_measured(), confidence=0.8),
    )

    assert any(isinstance(block, HeadingBlock) for block in result.output.blocks)
    assert result.output.meta.citations == ()
