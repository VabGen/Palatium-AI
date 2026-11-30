# tests/unit/test_recall_hint_sources.py

"""Подсказки recall несут свой источник (D4b-2).

Зачем источник нужен в промпте. Пока ``hint_items`` отдавал только ``(text, kind)``,
scratchpad-пин («сравни файлы A и B») и долгосрочный факт («предпочитает таблицы»)
приходили одной кучей в блок ``### Memory hints``: модель не могла отличить заметку
текущего треда от устойчивого предпочтения. Отдать пин отдельным блоком можно только
зная источник — иначе одна и та же строка попадёт в промпт дважды.

Здесь закреплено:

* у каждой подсказки есть ``source`` (``scratchpad`` / ``medium`` / ``graph``);
* бюджет считается **один** раз: обрезанная строка сохраняет свой источник;
* ``hint_texts`` остаётся проекцией тех же записей (порядок и тексты не меняются).
"""

from __future__ import annotations

from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle


def _bundle(*hits: MemoryHit, max_items: int = 4, max_chars: int = 800) -> MemoryRecallBundle:
    return MemoryRecallBundle(thread_id="t-hints", hits=hits, max_items=max_items, max_chars=max_chars)


def test_every_hint_record_carries_its_source() -> None:
    bundle = _bundle(
        MemoryHit(text="сравни файлы A и B", kind="fact", source="scratchpad"),
        MemoryHit(text="предпочитает таблицы", kind="preference", source="medium"),
        MemoryHit(text="контакт в Acme — Иванова", kind="entity", source="graph"),
    )

    records = bundle.hint_records()

    assert [(record.text, record.kind, record.source) for record in records] == [
        ("сравни файлы A и B", "fact", "scratchpad"),
        ("предпочитает таблицы", "preference", "medium"),
        ("контакт в Acme — Иванова", "entity", "graph"),
    ]


def test_hint_texts_stay_a_projection_of_the_same_records() -> None:
    """Два потребителя не должны видеть разный набор: тексты = записи без потерь."""
    bundle = _bundle(
        MemoryHit(text="сравни файлы A и B", kind="fact", source="scratchpad"),
        MemoryHit(text="предпочитает таблицы", kind="preference", source="medium"),
    )

    assert bundle.hint_texts == tuple(record.text for record in bundle.hint_records())


def test_clipped_hint_keeps_its_source() -> None:
    """Бюджет режет текст, а не происхождение: иначе пины станут неотличимы."""
    long_note = "x" * 200
    bundle = _bundle(MemoryHit(text=long_note, kind="fact", source="scratchpad"), max_chars=100)

    (record,) = bundle.hint_records()

    assert record.source == "scratchpad"
    assert len(record.text) <= 100


def test_empty_bundle_has_no_records() -> None:
    assert _bundle().hint_records() == ()
