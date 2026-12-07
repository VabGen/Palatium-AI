# src/palatium_ai/application/services/answer_export_service.py

"""Файл ответа по просьбе пользователя (ADR-0043 A2).

Пользователь написал «оформи в Word» — сервер рендерит **тот же** готовый
`ContentDocument` в названный носитель и регистрирует файл вложением треда
(ADR-0040). Это не второй писатель содержания: байты производит тот же экспортёр,
что и кнопка «Скачать», а решение о носителе принимает домен по тексту
(`domain/content/export_request.py`), не модель.

Почему не MCP-tool: tool вызывается до того, как финальный документ существует,
и не может отрендерить ответ, которого ещё нет. Почему без HITL: запись идёт в
собственный тред пользователя по его же просьбе, внешняя система не меняется.
"""

from __future__ import annotations

from structlog import get_logger

from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.application.services.document_export_service import (
    DocumentExportService,
    ExportFormatUnavailableError,
)
from palatium_ai.domain.content import (
    EXPORT_MEDIA_TYPES,
    ContentDocument,
    ExportCarrier,
    download_stem,
    requested_carriers,
)

logger = get_logger(__name__)


class AnswerExportService:
    """Рендерит запрошенный носитель и делает его вложением треда."""

    def __init__(
        self,
        *,
        export_service: DocumentExportService,
        attachment_service: AttachmentService,
        max_bytes: int,
    ) -> None:
        self._export_service = export_service
        self._attachment_service = attachment_service
        self._max_bytes = max_bytes

    async def export_requested(
        self,
        *,
        user_text: str,
        document: ContentDocument,
        thread_id: str,
        task_id: str,
        user_id: str,
    ) -> tuple[ExportCarrier, ...]:
        """Возвращает носители, которые удалось отдать файлом (пустой кортеж — не просили)."""
        carriers = requested_carriers(user_text)
        registered: list[ExportCarrier] = []
        for carrier in carriers:
            try:
                data = self._render(carrier, document)
            except ExportFormatUnavailableError as exc:
                # Пустой носитель не должен отменять остальные: pdf есть, docx нет.
                logger.warning("answer_export.format_unavailable", carrier=carrier, reason=str(exc)[:200])
                continue
            if len(data) > self._max_bytes:
                logger.warning(
                    "answer_export.too_large",
                    carrier=carrier,
                    size_bytes=len(data),
                    max_bytes=self._max_bytes,
                )
                continue
            attachment = await self._attachment_service.register_generated(
                user_id=user_id,
                thread_id=thread_id,
                filename=f"{download_stem(document.title)}.{carrier}",
                mime_type=EXPORT_MEDIA_TYPES[carrier],
                data=data,
                source_task_id=task_id,
            )
            registered.append(carrier)
            logger.info(
                "answer_export.registered",
                carrier=carrier,
                size_bytes=len(data),
                attachment_id=str(attachment.id),
            )
        return tuple(registered)

    def _render(self, carrier: ExportCarrier, document: ContentDocument) -> bytes:
        if carrier == "pdf":
            return self._export_service.export_pdf(document)
        if carrier == "docx":
            return self._export_service.export_docx(document)
        return self._export_service.export_xlsx(document)


__all__ = ["AnswerExportService"]
