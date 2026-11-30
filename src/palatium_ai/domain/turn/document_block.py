# src/palatium_ai/domain/turn/document_block.py

"""Блок ``ACTIVE DOCUMENT`` — с каким файлом идёт ход (SPEC-003 §4, SPEC-002 §4).

Зачем отдельный блок. Активный документ хранится в ``TurnState``, но история режется по
бюджету, и ход «сделай полный разбор файла» после компакции терял единственное указание на
файл — модель начинала спрашивать «какой файл?» при уже разрешённом вложении (I6: rehydrate
обязателен, но он тоже опирается на «какой файл»).

Что здесь **не** делается:

* нет имён файлов и текста: в ``TurnState`` лежат только UUID (``active_document_id``,
  ``resolved_attachments``), а имя/текст приходят из чтения вложения. Вписать «заявка.docx»
  значило бы выдумать факт (I7) — ровно тот дефект, из-за которого SPEC-003 вообще появился;
* нет догадки при нескольких файлах: ``active_document_id is None`` (проекция не выбирает
  за пользователя) — блок честно перечисляет разрешённые вложения и не назначает активное.
"""

from __future__ import annotations

from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.turn.state import TurnState

#: Ярлык блока. Не переводится: на него ссылаются спека и агентные промпты, а значения под
#: ним — машинные идентификаторы, а не фразы для пользователя.
BLOCK_HEADER = "ACTIVE DOCUMENT (turn state):"

_ACTIVE_LINE = "- active_document_id: {attachment_id}"
_RESOLVED_LINE = "- resolved_attachment_ids: {attachment_ids}"


def render_active_document(state: TurnState) -> Message | None:
    """``system``-сообщение о документе хода или ``None``, если вложений нет.

    Отсутствие файла — молчание, а не строка «файла нет»: пустая инструкция стоит токенов и
    ничего не сообщает, а отрицание («файла нет») в промпте читается моделью как тема хода.
    """
    if state.active_document_id is None and not state.resolved_attachments:
        return None

    lines = [BLOCK_HEADER]
    if state.active_document_id is not None:
        lines.append(_ACTIVE_LINE.format(attachment_id=state.active_document_id))
    if state.resolved_attachments:
        resolved = ", ".join(str(attachment_id) for attachment_id in state.resolved_attachments)
        lines.append(_RESOLVED_LINE.format(attachment_ids=resolved))
    return Message(role="system", origin="turn_state", content="\n".join(lines))


__all__ = ["BLOCK_HEADER", "render_active_document"]
