# tests/unit/test_answer_prose_boundary.py

"""Шов 3 (владелец, шаг 4): дамп инструмента и ложное «файлов нет» не доходят до человека.

(c) результат инструмента не печатается как сырой JSON или дамп полей (``document_id``,
``"stub"``); (d) «файлы не прикреплены» не заявляется, когда файлы в треде есть (I7).
Проверка идёт через ``ToolPayloadLeakPolicy`` / ``AttachmentPresencePolicy`` и через
реальную границу ``align_formatter_meta`` — ту, через которую проходят все пути Formatter.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    ContentDocument,
    DocumentMeta,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.answer_prose_boundary import (
    AttachmentPresencePolicy,
    ToolPayloadLeakPolicy,
)

_DUMP = '{"stub": true, "tool": "search_documents", "total": 3, "hits": [{"document_id": "0f3a", "title": "Договор поставки"}]}'


def _document(*blocks: object, locale: str = "ru") -> ContentDocument:
    return ContentDocument(
        locale=locale,
        title=None,
        blocks=blocks,  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.7, interaction="none"),
    )


def _formatter_input(**overrides: object) -> FormatterInput:
    packet = ContextPacket(
        task_id="t1",
        user_text="мой отдел",
        task_kind="knowledge_request",
        route="formatter",
        route_plan="format only",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            requires_tool_call=False,
            rationale="format",
        ),
        context_summary="Сотрудник просит свой отдел.",
    )
    return FormatterInput(task_id="t1", context_packet=packet, **overrides)  # type: ignore[arg-type]


def test_payload_dump_is_never_answer_text() -> None:
    """(c) stub-JSON и document_id вырезаны — ни JSON-структур, ни внутренних id."""
    document = _document(ParagraphBlock(text=f"По вашему вопросу в файле\n\n• {_DUMP}"))

    sanitized = ToolPayloadLeakPolicy.sanitize_document(document)
    text = sanitized.plain_text()

    assert "{" not in text
    assert '"' not in text
    assert "document_id" not in text
    assert "stub" not in text


def test_payload_field_dump_in_prose_is_removed() -> None:
    document = _document(ParagraphBlock(text="Найден документ, document_id: 0f3a. Проверьте реквизиты."))

    text = ToolPayloadLeakPolicy.sanitize_document(document).plain_text()

    assert "document_id" not in text
    assert "Проверьте реквизиты" in text


def test_human_answer_without_payload_is_untouched() -> None:
    document = _document(ParagraphBlock(text="В договоре указана сумма 120 000 BYN."))

    assert ToolPayloadLeakPolicy.sanitize_document(document) is document


def test_dump_inside_list_items_is_removed() -> None:
    document = _document(
        ListBlock(items=(ListItem(text="Договор поставки"), ListItem(text=_DUMP))),
    )

    text = ToolPayloadLeakPolicy.sanitize_document(document).plain_text()

    assert "Договор поставки" in text
    assert "document_id" not in text


def test_false_absence_claim_is_not_asserted_when_thread_has_files() -> None:
    """(d) I7: файлы в треде есть — утверждение «не прикреплены» снимается."""
    document = _document(
        ParagraphBlock(text="В текущем сообщении файлы не прикреплены. В вашем отделе 4 сотрудника."),
    )

    text = AttachmentPresencePolicy.sanitize_document(document, has_thread_files=True).plain_text()

    assert "не прикреплены" not in text
    assert "В вашем отделе 4 сотрудника" in text


def test_absence_claim_survives_when_thread_has_no_files() -> None:
    document = _document(ParagraphBlock(text="В текущем сообщении файлы не прикреплены."))

    text = AttachmentPresencePolicy.sanitize_document(document, has_thread_files=False).plain_text()

    assert "не прикреплены" in text


def test_grounded_document_not_found_is_not_an_absence_claim() -> None:
    """«Документ не найден» — законный grounded-отказ, не утверждение о вложениях."""
    document = _document(ParagraphBlock(text="Документ с таким номером не найден. Уточните реквизиты."))

    assert AttachmentPresencePolicy.claims_absent(document.plain_text()) is False
    assert AttachmentPresencePolicy.sanitize_document(document, has_thread_files=True) is document


def test_align_formatter_meta_is_the_single_user_facing_boundary() -> None:
    """Одна граница: дамп и ложное «файлов нет» снимаются на всех путях Formatter."""
    document = _document(
        ParagraphBlock(text=f"В текущем сообщении файлы не прикреплены. {_DUMP}"),
        ParagraphBlock(text="Ваш отдел — договорный."),
    )

    aligned = align_formatter_meta(document, _formatter_input(has_thread_files=True))
    text = aligned.plain_text()

    assert "не прикреплены" not in text
    assert "{" not in text
    assert "document_id" not in text
    assert "Ваш отдел — договорный" in text
