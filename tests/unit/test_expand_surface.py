"""Formatter surface gate degrades inventing expand answers to file quotes."""

from __future__ import annotations

from palatium_ai.application.agents.formatter.expand_surface import (
    document_from_extractive_answer,
    enforce_expand_surface,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ListBlock, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_FILE = (
    "Стороны: ООО «Альфа» и ООО «Бета».\n"
    "Срок поставки: 30 календарных дней.\n"
    "Ответственность: 0,1 % в день, не более 10 % суммы.\n"
)
_PRIOR = "ООО «Альфа» и ООО «Бета». 30 календарных дней."
_BAD = "Паспорт договора. Тип документа: поставка. Поставщик и покупатель."


def _packet(*, fence: str = _FILE, response_shape: str = "auto") -> ContextPacket:
    return ContextPacket(
        task_id="t1",
        user_text="tell me more",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="research then format",
        requires_mcp=False,
        response_shape=response_shape,  # type: ignore[arg-type]
        grounding="required",
        execution_plan=ToolExecutionPlan(
            strategy="retrieve_then_reason",
            requires_tool_call=False,
            rationale="research",
        ),
        context_summary="expand surface",
        untrusted_context=fence,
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


def test_expand_surface_degrades_inventing_answer() -> None:
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    plain = out.plain_text()
    assert "Углубление недоступно" in plain
    assert "Альфа" in plain


def test_expand_surface_skips_non_expand() -> None:
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(),
        response_locale="ru-RU",
        transformation="none",
        prior_context=_PRIOR,
        refers_to_prior=True,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    assert out.plain_text().strip() == _BAD


def test_expand_surface_skips_first_pass_without_refers_to_prior() -> None:
    """First-pass analysis mis-tagged expand must not become «Углубление недоступно»."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(response_shape="document_analysis"),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=False,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    assert out.plain_text().strip() == _BAD
    assert "Углубление недоступно" not in out.plain_text()


def test_expand_surface_runs_on_document_analysis_when_prior_bound() -> None:
    """SPEC-008 S5: sticky analysis + «подробнее» still gets ExpandAnswerPolicy."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(response_shape="document_analysis"),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    plain = out.plain_text()
    assert "Углубление недоступно" in plain
    assert "Альфа" in plain


def test_expand_surface_skips_without_prior() -> None:
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(response_shape="inventory"),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=None,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    assert "Углубление недоступно" not in out.plain_text()


def test_document_from_extractive_opens_list_not_wall() -> None:
    jammed = (
        "Раскрытие условий из файла по пунктам: "
        "[1] 1.1 Предмет. [2] 4.4 Срок уведомления о сбоях ЭСЧФ. "
        "[3] 4.4 Срок уведомления о сбоях ЭСЧФ."
    )
    doc = document_from_extractive_answer(jammed, locale="ru-RU")
    assert isinstance(doc.blocks[0], ParagraphBlock)
    assert any(isinstance(block, ListBlock) for block in doc.blocks)
    list_block = next(block for block in doc.blocks if isinstance(block, ListBlock))
    assert len(list_block.items) >= 2


def test_expand_surface_focused_extractive_keeps_high_confidence() -> None:
    """Focused surface fallback is living extractive — not banner @0.55."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
        raw_user_text="подробнее про Альфа",
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    plain = out.plain_text()
    assert "Углубление недоступно" not in plain
    assert "Альфа" in plain
    assert out.meta.confidence >= 0.7
    assert out.meta.requires_review is False


def test_expand_surface_reshapes_ok_extractive_wall() -> None:
    wall = "По вашему вопросу в файле: 1. 4.4. Срок уведомления о сбоях ЭСЧФ — 3 рабочих дня. 2. Штраф 10 % стоимости услуг."
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(fence=("4.4. Срок уведомления о сбоях ЭСЧФ — 3 рабочих дня.\nШтраф 10 % стоимости услуг.\n")),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
        raw_user_text="а зачем пункт 4.4 они же одинаковые",
    )
    out = enforce_expand_surface(_doc(wall), task)
    assert any(isinstance(block, ListBlock) for block in out.blocks)


def test_expand_surface_never_paints_page_addresses() -> None:
    """L18/L25: the degraded body is built after the vocabulary boundary ran.

    The file fence carries ``[[page N]]`` — our navigation address, not user prose — and
    the surface gate used to print it as a bullet ("• [[page 1]]"). The gate output must
    go through the same internal-vocabulary boundary as every other document.
    """
    fence = "[[page 1]]\nСтороны: ООО «Альфа» и ООО «Бета».\nСрок поставки: 30 календарных дней.\n"
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(fence=fence),
        response_locale="ru-RU",
        transformation="expand",
        prior_context=_PRIOR,
        refers_to_prior=True,
    )
    out = enforce_expand_surface(_doc(_BAD), task)
    plain = out.plain_text()
    assert "[[" not in plain
    assert "page 1" not in plain.casefold()
    assert "Альфа" in plain
