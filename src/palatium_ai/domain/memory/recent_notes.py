# src/palatium_ai/domain/memory/recent_notes.py

"""Блок ``RECENT NOTES`` — заметки пользователя этого треда, отдельно от фактов (D4b-2).

Что это за данные. Scratchpad-пин — то, что пользователь сказал сделать **в этом треде**
(«сравни файлы A и B», «не пересказывай файл целиком»). Это не факт о человеке и не
устойчивое предпочтение: пин живёт до конца задачи, а профиль — до конца отношений.

Почему отдельный блок, а не строка в ``### Memory hints``:

* подсказка памяти — это находка recall (может быть и орг-сущностью, и графом), а пин —
  прямая просьба пользователя; смешивая их, модель не понимает, что обязательно, а что
  справочно;
* статус блока виден в заголовке, поэтому не зависит от того, попала ли строка в окно
  бюджета целиком.

Что здесь намеренно **не** делается: нет отбора и нет дедупликации — отбор делает
``MemoryRecallBundle`` (один бюджет, 065), здесь только разметка; текст берётся дословно
из пина (правка текста заметки была бы вторым мнением о её содержании).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from palatium_ai.core.prompting.fences import contains_envelope_marker
from palatium_ai.domain.dialog.messages import Message

#: Ярлык блока. Не переводится: имя протокольного блока, а не фраза для пользователя.
BLOCK_HEADER = "RECENT NOTES (user):"

#: Origin блока: слова пользователя, но не реплика этого хода — пин из ранних сообщений.
#: ``system`` обязателен (I4): в промпте это инструкция, а не речь в транскрипте.
ORIGIN: Literal["memory_notes"] = "memory_notes"

#: Закрытый набор исходов канала (D4b-3). Два «отброшено» — это разные факты:
#: ``dropped_blank`` терять нечего (пин был из пробелов), ``dropped_marker`` — guard I4
#: снял реальную просьбу пользователя, и это требует реакции, а не «обычного хода».
NotesOutcome = Literal["delivered", "delivered_partial", "dropped_marker", "dropped_blank"]


def render_recent_notes(notes: Sequence[str]) -> Message | None:
    """Собрать ``system``-сообщение заметок или ``None``, если сказать нечего.

    Порядок строк = порядок подсказок: сортировка была бы вторым правилом отбора.
    """
    lines, _, _ = _split_notes(notes)
    if not lines:
        return None
    return Message(role="system", origin=ORIGIN, content="\n".join([BLOCK_HEADER, *lines]))


def classify_recent_notes(notes: Sequence[str]) -> NotesOutcome | None:
    """Почему блок доставлен/пуст — тем же проходом, что и рендер (один предикат).

    ``None`` означает «заметок не было»: обычный ход не двигает ни одной серии счётчика,
    иначе ``dropped`` стал бы синонимом «хода без пина» (SLO-M2).

    ``delivered_partial`` — единственный способ не потерять смешанный случай: одна
    живая строка ещё не значит, что все просьбы доехали. Пустая строка рядом с живой
    потерю не создаёт: терять в ней нечего.
    """
    if not notes:
        return None
    lines, _, marked = _split_notes(notes)
    if lines:
        return "delivered_partial" if marked else "delivered"
    return "dropped_marker" if marked else "dropped_blank"


def _split_notes(notes: Sequence[str]) -> tuple[list[str], int, int]:
    """Один проход: (живые строки, пустых, с маркером) — рендер и исход не разойдутся."""
    lines: list[str] = []
    blank = 0
    marked = 0
    for note in notes:
        text = note.strip()
        if not text:
            blank += 1
        elif contains_envelope_marker(text):
            # Маркер сломал бы I4 на конструкторе ``Message``. Пропуск, а не очистка:
            # «подправленный» пин — уже не то, что пользователь просил. Предикат —
            # грамматика фенса, поэтому заметка про ``a << b`` не теряется.
            marked += 1
        else:
            lines.append(f"- {text}")
    return lines, blank, marked


__all__ = ["BLOCK_HEADER", "ORIGIN", "NotesOutcome", "classify_recent_notes", "render_recent_notes"]
