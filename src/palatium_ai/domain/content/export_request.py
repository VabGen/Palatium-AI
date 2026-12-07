# src/palatium_ai/domain/content/export_request.py

"""Какой файл просит пользователь — детерминированно, без решения LLM (ADR-0043 A2).

Пользователь пишет «оформи в Word» — это запрос на файл, а не на другой ответ.
Решение принимает сервер по тексту: экспорт — не творческий акт, и модель не должна
выбирать носитель за человека (её ответ один и тот же `ContentDocument`).

Правило намеренно узкое: носитель засчитывается, только если рядом с его словом
стоит **глагол доставки** («сделай», «выгрузи», «сохрани», «в формате …», «файл»).
Поэтому «проанализируй PDF» файла не создаёт, а «сделай PDF» — создаёт.
"""

from __future__ import annotations

import re

from typing import Final, Literal

ExportCarrier = Literal["pdf", "docx", "xlsx"]

#: MIME носителей: одно место, из которого живут и скачивание, и вложение.
EXPORT_MEDIA_TYPES: Final[dict[ExportCarrier, str]] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

#: Слова носителя. Кириллица — стем, чтобы «ворде», «экселе», «вордовский» читались.
_CARRIER_PATTERNS: Final[tuple[tuple[ExportCarrier, re.Pattern[str]], ...]] = (
    ("pdf", re.compile(r"(?<!\w)(?:pdf|пдф)(?!\w)", re.IGNORECASE)),
    ("docx", re.compile(r"(?<!\w)(?:docx|word|ворд[а-яё]*)(?!\w)", re.IGNORECASE)),
    ("xlsx", re.compile(r"(?<!\w)(?:xlsx|excel|эксел[а-яё]*|ексел[а-яё]*)(?!\w)", re.IGNORECASE)),
)

#: Глагол/оборот доставки: без него упоминание формата — это тема разговора, не заказ.
_DELIVERY_CUES: Final = re.compile(
    r"(?:сделай|сформируй|оформи|выгрузи|сохрани|скачай|экспортируй|конвертируй|"
    r"преобразуй|переведи|пришли|отправь|сгенерируй|создай|"
    r"в\s+формате|в\s+виде|файл|"
    r"make|create|export|convert|save|download)",
    re.IGNORECASE,
)

#: Отказ рядом с глаголом («не сохраняй в PDF») снимает запрос.
_NEGATION: Final = re.compile(
    r"не\s+(?:надо|нужно|сохраняй|делай|выгружай|экспортируй|присылай|формируй)",
    re.IGNORECASE,
)

#: Окно перед словом носителя: «…оформи отчёт в Word». Длиннее — начнём читать
#: предыдущее предложение и засчитаем чужой глагол.
_WINDOW_CHARS: Final = 48


def requested_carriers(text: str) -> tuple[ExportCarrier, ...]:
    """Носители, которые пользователь попросил файлом, в порядке упоминания."""
    if not text.strip():
        return ()
    hits: list[tuple[int, ExportCarrier]] = []
    for carrier, pattern in _CARRIER_PATTERNS:
        for match in pattern.finditer(text):
            window = _last_sentence(text[max(0, match.start() - _WINDOW_CHARS) : match.start()])
            if _NEGATION.search(window) or _DELIVERY_CUES.search(window) is None:
                continue
            hits.append((match.start(), carrier))
    return _dedupe_in_order(hits)


def download_stem(title: str | None) -> str:
    """Имя файла без расширения: одно правило для кнопки «Скачать» и для вложения."""
    if not title:
        return "palatium-answer"
    cleaned = "".join(ch if ch.isalnum() or ch in "-_ " else "" for ch in title)
    cleaned = cleaned.strip().replace(" ", "-")[:60]
    return cleaned or "palatium-answer"


#: Граница предложения. Точка внутри `.xlsx` и последняя точка окна — не конец
#: фразы (окно обрезано прямо перед словом носителя), иначе расширение отрезает
#: «сохрани файл» от слова и заказ теряется.
_SENTENCE_END: Final = re.compile(r"[.!?](?=\s)|\n")


def _last_sentence(before: str) -> str:
    """Хвост после последнего разделителя: глагол из прошлого предложения не считается."""
    boundaries = list(_SENTENCE_END.finditer(before))
    return before[boundaries[-1].end() :] if boundaries else before


def _dedupe_in_order(hits: list[tuple[int, ExportCarrier]]) -> tuple[ExportCarrier, ...]:
    ordered: list[ExportCarrier] = []
    for _, carrier in sorted(hits):
        if carrier not in ordered:
            ordered.append(carrier)
    return tuple(ordered)


__all__ = ["EXPORT_MEDIA_TYPES", "ExportCarrier", "download_stem", "requested_carriers"]
