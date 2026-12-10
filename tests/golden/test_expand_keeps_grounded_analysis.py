"""Golden (P9.2): an honest multi-document review keeps its analysis.

L18/L25 (live): «Прикладываю документы по сделке» → «сделай полный разбор файла». The
expand gate read the user's own words («полный разбор») and the date in another notation
(«03.02.2026» against «3 февраля 2026 года») as invented facts, replaced the whole answer
with the «Углубление недоступно» quote dump, and the L grader failed that dump on
internal vocabulary. No LLM here: the fence and the answer reproduce the live shape.

The second test is the same boundary from the other side — a genuinely new number must
still be replaced by quotes, so the fix is a false-positive repair, not a weaker gate.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.expand_surface import enforce_expand_surface
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_FENCE = (
    "Договор поставки № ДП-12/2026\n"
    "г. Минск, 3 февраля 2026 года\n"
    "Поставщик: ООО «Гамма», УНП 300000333\n"
    "Покупатель: ООО «Дельта», УНП 400000444\n"
    "Пункт 4.4. Поставка осуществляется партиями по заявке Покупателя в течение 5 рабочих дней.\n"
    "Пункт 5.4. Оплата производится в течение 20 банковских дней с даты приёмки партии.\n"
    "Пункт 6.2. За просрочку оплаты начисляется пеня 0,15% за каждый день просрочки.\n"
)
_PRIOR = "Договор поставки № ДП-12/2026 от 3 февраля 2026 года, стороны ООО «Гамма» и ООО «Дельта»."
_ASK = "сделай полный разбор файла"
#: Shape recorded from the live run: the ask's own words plus a date in another notation.
_GOOD = (
    "Полный разбор приложенных документов: договор поставки № ДП-12/2026 от 03.02.2026 "
    "заключён в Минске между ООО «Гамма» и ООО «Дельта». Поставка идёт партиями по заявке "
    "Покупателя в течение 5 рабочих дней, оплата — в течение 20 банковских дней с даты "
    "приёмки партии. За просрочку оплаты начисляется пеня 0,15% за каждый день просрочки."
)
#: Same answer with one number the fence does not have — must still fail closed.
_INVENTED = _GOOD.replace("в течение 5 рабочих дней", "в течение 45 рабочих дней")


def _packet() -> ContextPacket:
    return ContextPacket(
        task_id="p9-2-expand-golden",
        user_text=_ASK,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="research then format",
        requires_mcp=False,
        response_shape="auto",
        grounding="required",
        execution_plan=ToolExecutionPlan(
            strategy="retrieve_then_reason",
            requires_tool_call=False,
            rationale="expand surface",
        ),
        context_summary="multi-document review",
        untrusted_context=_FENCE,
    )


def _doc(text: str) -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="",
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(confidence=0.8, requires_review=False),
    )


def _task() -> FormatterInput:
    return FormatterInput(
        task_id="p9-2-expand-golden",
        context_packet=_packet(),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
        raw_user_text=_ASK,
    )


def test_multi_document_review_keeps_its_analysis() -> None:
    """Ask words and the same date in another notation are not invented facts."""
    plain = enforce_expand_surface(_doc(_GOOD), _task()).plain_text()
    assert "Углубление недоступно" not in plain
    assert "полный разбор" in plain.casefold()
    assert "03.02.2026" in plain
    assert "пеня 0,15%" in plain


def test_multi_document_review_still_degrades_a_new_number() -> None:
    """Control: one figure the fence never has still replaces the answer with quotes."""
    plain = enforce_expand_surface(_doc(_INVENTED), _task()).plain_text()
    assert "Углубление недоступно" in plain
    assert "45 рабочих дней" not in plain
