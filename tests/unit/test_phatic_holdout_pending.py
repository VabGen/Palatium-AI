"""Holdout phatic corpus — utterances authored by the product owner (Vabishchevich_H).

Provenance: pasted verbatim by the owner in chat on 2026-12-03 as «holdout-реплики:»
(not agent-invented). Measurement only — do not edit ``_PHATIC_TOKENS`` for this table.
"""

from __future__ import annotations

from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

#: 20 owner-authored holdout utterances (chat 2026-12-03).
_HOLDOUT: tuple[str, ...] = (
    "привет",
    "как ты",
    "я норм",
    "сделай полный разбор файла",
    "сравни с файлом договор и покажи отличия",
    "сделай реферирования файла",
    "подготовь проект ответа",
    "проверь файл заявление на соответствие законодательству РБ",
    "какой Основной долг",
    "сравни файлы договор",
    "какие файлы ты сравнивал",
    "да то что надо спасибо",
    "проверь файл договор и дай рекомендации и риски по выполнению",
    "спасибо",
    "а что там с ответом на файл заявление",
    "сравни файлы",
    "что конкретно отличается в разделе 5",
    "не понял покажи в одном файле и что в другом",
    "что ты знаешь обо мне",
    "о чем я тебя спрашивал?",
)


def test_phatic_holdout_size() -> None:
    assert len(_HOLDOUT) >= 20


def test_phatic_holdout_table_without_rule_edits() -> None:
    rows = [(text, ExtractAdmissionPolicy.is_phatic_only(text)) for text in _HOLDOUT]
    assert len(rows) == len(_HOLDOUT)
    # Pure social lines in this holdout must stay phatic; contentful asks must not.
    by_text = dict(rows)
    assert by_text["привет"] is True
    assert by_text["как ты"] is True
    assert by_text["спасибо"] is True
    assert by_text["я норм"] is True  # affirmation shell after filler tokens
    assert by_text["да то что надо спасибо"] is True
    assert by_text["сравни файлы"] is False
    assert by_text["что ты знаешь обо мне"] is False
    assert by_text["о чем я тебя спрашивал?"] is False
