"""Почему блок ``RECENT NOTES`` пуст — это разные факты, а не один (D4b-3, шов 2).

Счётчик канала знал только ``dropped``, поэтому два несопоставимых случая считались
одним: (а) заметка состояла из пробелов — терять нечего; (б) заметка содержала
сервисный маркер ``<<<…>>>`` и была снята guard-ом I4 — потеряна **просьба
пользователя**. Второй случай требует реакции, первый не требует ничего, а по одной
серии их не различить.

Тест держит границу между четырьмя исходами и то, что ``render_recent_notes`` и
классификация не могут разойтись: блок рисуется и исход считается по одному проходу.
"""

from __future__ import annotations

from palatium_ai.domain.memory.recent_notes import (
    BLOCK_HEADER,
    classify_recent_notes,
    render_recent_notes,
)

_PIN = "сравни файлы A и B и дай вывод таблицей"


def test_a_clean_pin_is_delivered() -> None:
    assert classify_recent_notes([_PIN]) == "delivered"
    block = render_recent_notes([_PIN])
    assert block is not None
    assert block.content == f"{BLOCK_HEADER}\n- {_PIN}"


def test_a_whitespace_only_pin_is_blank_not_a_lost_instruction() -> None:
    assert classify_recent_notes(["   "]) == "dropped_blank"
    assert classify_recent_notes(["\n\t "]) == "dropped_blank"
    assert render_recent_notes(["   "]) is None


def test_a_marked_pin_is_withheld_by_the_i4_guard_and_says_so() -> None:
    """Настоящий протокол (``<<<…>>>``) не чистится: подправленная просьба — уже не просьба (I4)."""
    assert classify_recent_notes(["сделай <<<TOOL_RESULT>>> и покажи"]) == "dropped_marker"
    assert render_recent_notes(["сделай <<<TOOL_RESULT>>> и покажи"]) is None


def test_a_pin_with_two_brackets_is_delivered_because_it_is_not_a_token() -> None:
    """``<<tool:search>>`` открыть конверт не может, поэтому это слова пользователя.

    Широкий guard удалял такую просьбу и считал потерю — то есть придумывал утрату,
    которой не было. Маркером считаются только ``<<<`` и ``>>>`` (грамматика фенса).
    """
    assert classify_recent_notes(["покажи <<decision>> из треда"]) == "delivered"
    block = render_recent_notes(["покажи <<decision>> из треда"])
    assert block is not None
    assert "<<decision>>" in block.content


def test_a_mixed_batch_delivers_what_it_can_and_reports_the_loss() -> None:
    """Одна живая строка ещё не значит «всё доставлено»: снятый пин — потеря."""
    notes = [_PIN, "покажи <<<HITL_CHOICE_RESUME>>> из треда"]

    assert classify_recent_notes(notes) == "delivered_partial"
    block = render_recent_notes(notes)
    assert block is not None
    assert block.content == f"{BLOCK_HEADER}\n- {_PIN}"


def test_no_notes_at_all_is_not_a_drop() -> None:
    """Обычный ход не двигает ни одной серии: иначе знаменатель врёт (SLO-M2)."""
    assert classify_recent_notes([]) is None
    assert render_recent_notes([]) is None


def test_a_blank_line_next_to_a_delivered_pin_is_not_a_loss() -> None:
    """Пустая строка ничего не теряла, поэтому не делает ход «частичным»."""
    assert classify_recent_notes([_PIN, "   "]) == "delivered"
