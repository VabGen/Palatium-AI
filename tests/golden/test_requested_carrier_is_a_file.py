"""Golden: названный носитель — это файл в треде, а не другой ответ (ADR-0043 A2).

Пользователь пишет «оформи в Word» — и должен получить тот же `ContentDocument`,
отрендеренный в DOCX и прикреплённый к треду. Кейс держит весь шов целиком, без
LLM: домен читает просьбу из текста, сервис рендерит настоящий файл настоящим
экспортёром, а вложение регистрируется со stem'ом из заголовка.

Почему без фейкового экспортёра: unit-тест уже проверяет маршрут; здесь важно, что
приложенные байты — валидный Word с содержанием ответа, а не заглушка с правильным
расширением.
"""

from __future__ import annotations

import io

from typing import Any, cast

import pytest

from docx import Document as DocxDocument

from palatium_ai.application.services.answer_export_service import AnswerExportService
from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.application.services.document_export_service import DocumentExportService
from palatium_ai.domain.content import (
    ContentDocument,
    DocumentMeta,
    ParagraphBlock,
    TableBlock,
    requested_carriers,
)
from palatium_ai.infrastructure.export.docx import ContentDocumentDocxExporter
from palatium_ai.infrastructure.export.pdf import ContentDocumentPdfExporter
from palatium_ai.infrastructure.export.xlsx import ContentDocumentXlsxExporter

_TITLE = "Ответ по обращению"
_INTRO = "Проблемы, описанные в обращении, требуют межведомственного решения."


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title=_TITLE,
        blocks=(
            ParagraphBlock(text=_INTRO),
            TableBlock(
                columns=("Реквизит", "Значение"),
                rows=(("Адресат", "Республиканский совет"),),
            ),
        ),
        meta=DocumentMeta(confidence=0.9),
    )


class _RecordingAttachments:
    def __init__(self) -> None:
        self.registered: list[dict[str, Any]] = []

    async def register_generated(self, **kwargs: Any) -> Any:
        self.registered.append(kwargs)

        class _Attachment:
            id = "att-golden"

        return _Attachment()


def _service(attachments: _RecordingAttachments) -> AnswerExportService:
    return AnswerExportService(
        export_service=DocumentExportService(
            ContentDocumentPdfExporter(),
            ContentDocumentDocxExporter(),
            ContentDocumentXlsxExporter(),
        ),
        attachment_service=cast("AttachmentService", attachments),
        max_bytes=50 * 1024 * 1024,
    )


@pytest.mark.asyncio()
async def test_a_named_carrier_becomes_a_real_docx_attachment() -> None:
    attachments = _RecordingAttachments()

    carriers = await _service(attachments).export_requested(
        user_text="Оформи это обращение в Word, пожалуйста",
        document=_document(),
        thread_id="thread-1",
        task_id="turn-1",
        user_id="user-1",
    )

    assert carriers == ("docx",)
    assert len(attachments.registered) == 1
    payload = attachments.registered[0]
    assert payload["filename"] == "Ответ-по-обращению.docx"
    assert payload["thread_id"] == "thread-1"

    # Байты действительно Word с нашим содержанием, а не что-то с расширением .docx.
    document = DocxDocument(io.BytesIO(payload["data"]))
    body = "\n".join(paragraph.text for paragraph in document.paragraphs)
    tables = "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
    assert _INTRO in body
    assert "Республиканский совет" in tables


@pytest.mark.asyncio()
async def test_a_topic_mention_does_not_create_a_file() -> None:
    """«Проанализируй PDF» — это чтение вложения; файла в ответ не появляется."""
    attachments = _RecordingAttachments()

    carriers = await _service(attachments).export_requested(
        user_text="Проанализируй приложенный PDF и перескажи",
        document=_document(),
        thread_id="thread-1",
        task_id="turn-1",
        user_id="user-1",
    )

    assert requested_carriers("Проанализируй приложенный PDF") == ()
    assert carriers == ()
    assert attachments.registered == []
