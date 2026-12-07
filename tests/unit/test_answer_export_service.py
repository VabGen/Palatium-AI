# tests/unit/test_answer_export_service.py

"""ADR-0043 A2: «сделай в Word» — это файл, а не второй ответ.

Носитель выбирает домен по тексту пользователя, байты производит тот же экспортёр,
что и кнопка «Скачать», а результат становится обычным вложением треда. Тесты
держат границу: ложное срабатывание на слове «PDF» без просьбы, отсутствие
экспортёра и превышение лимита не должны ломать ход — и не должны тихо подменять
формат.
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from palatium_ai.application.services.answer_export_service import AnswerExportService
from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.application.services.document_export_service import (
    DocumentExportService,
    ExportFormatUnavailableError,
)
from palatium_ai.domain.content import (
    ContentDocument,
    DocumentMeta,
    ExportCarrier,
    ParagraphBlock,
    download_stem,
    requested_carriers,
)


def _document(title: str = "Отчёт по обращению") -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title=title,
        blocks=(ParagraphBlock(text="Короткое введение."),),
        meta=DocumentMeta(confidence=0.9),
    )


class _FakeExportService:
    """Экспортёр без библиотек: тест про маршрут носителя, не про рендер."""

    def __init__(self, *, unavailable: set[ExportCarrier] | None = None, pad: int = 0) -> None:
        self.unavailable = unavailable or set()
        self.pad = pad

    def export_pdf(self, document: ContentDocument) -> bytes:
        return self._render("pdf")

    def export_docx(self, document: ContentDocument) -> bytes:
        return self._render("docx")

    def export_xlsx(self, document: ContentDocument) -> bytes:
        return self._render("xlsx")

    def _render(self, carrier: ExportCarrier) -> bytes:
        if carrier in self.unavailable:
            raise ExportFormatUnavailableError(carrier)
        return b"%PDF-1.4" + b"x" * self.pad


class _FakeAttachmentService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def register_generated(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)

        class _Attachment:
            id = "att-1"

        return _Attachment()


def _service(
    export: _FakeExportService,
    attachments: _FakeAttachmentService,
    *,
    max_bytes: int = 10 * 1024 * 1024,
) -> AnswerExportService:
    return AnswerExportService(
        export_service=cast("DocumentExportService", export),
        attachment_service=cast("AttachmentService", attachments),
        max_bytes=max_bytes,
    )


@pytest.mark.parametrize(
    "text,expected",
    (
        ("Оформи отчёт в Word", ("docx",)),
        ("Сделай таблицу в Excel", ("xlsx",)),
        ("Выгрузи результат в PDF", ("pdf",)),
        ("сделай в формате pdf и docx", ("pdf", "docx")),
        ("Сохрани файл .xlsx", ("xlsx",)),
        ("Сконвертируй в вордовский документ", ("docx",)),
    ),
)
def test_requested_carriers_recognises_delivery_request(text: str, expected: tuple[str, ...]) -> None:
    assert requested_carriers(text) == expected


@pytest.mark.parametrize(
    "text",
    (
        "Проанализируй PDF, который я приложил",
        "Что написано в Excel-файле вложения?",
        "Не сохраняй в PDF, просто расскажи",
        "Сделай вывод по документу",
        "",
    ),
)
def test_requested_carriers_ignores_topics_and_negations(text: str) -> None:
    assert requested_carriers(text) == ()


def test_download_stem_is_shared_with_download_button() -> None:
    assert download_stem("Отчёт по обращению") == "Отчёт-по-обращению"
    assert download_stem(None) == "palatium-answer"
    assert download_stem("  ?!  ") == "palatium-answer"


@pytest.mark.asyncio()
async def test_export_requested_registers_attachment_for_named_carrier() -> None:
    attachments = _FakeAttachmentService()
    service = _service(_FakeExportService(), attachments)

    registered = await service.export_requested(
        user_text="Оформи отчёт в Word",
        document=_document(),
        thread_id="thread-1",
        task_id="task-1",
        user_id="user-1",
    )

    assert registered == ("docx",)
    assert len(attachments.calls) == 1
    call = attachments.calls[0]
    assert call["filename"] == "Отчёт-по-обращению.docx"
    assert call["mime_type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert call["thread_id"] == "thread-1"
    assert call["source_task_id"] == "task-1"


@pytest.mark.asyncio()
async def test_export_requested_is_noop_without_a_request() -> None:
    attachments = _FakeAttachmentService()
    service = _service(_FakeExportService(), attachments)

    registered = await service.export_requested(
        user_text="Проанализируй приложенный PDF",
        document=_document(),
        thread_id="thread-1",
        task_id="task-1",
        user_id="user-1",
    )

    assert registered == ()
    assert attachments.calls == []


@pytest.mark.asyncio()
async def test_missing_exporter_does_not_block_other_carriers() -> None:
    """PDF нет — DOCX всё равно отдаём: пустой носитель не отменяет запрос."""
    attachments = _FakeAttachmentService()
    service = _service(_FakeExportService(unavailable={"pdf"}), attachments)

    registered = await service.export_requested(
        user_text="сделай pdf и docx",
        document=_document(),
        thread_id="thread-1",
        task_id="task-1",
        user_id="user-1",
    )

    assert registered == ("docx",)
    assert [call["filename"].rsplit(".", 1)[-1] for call in attachments.calls] == ["docx"]


@pytest.mark.asyncio()
async def test_oversize_export_is_not_registered() -> None:
    attachments = _FakeAttachmentService()
    service = _service(_FakeExportService(pad=64), attachments, max_bytes=8)

    registered = await service.export_requested(
        user_text="выгрузи в pdf",
        document=_document(),
        thread_id="thread-1",
        task_id="task-1",
        user_id="user-1",
    )

    assert registered == ()
    assert attachments.calls == []
