"""«поясни пункт N» selects that numbered clause or honest missing copy."""

from __future__ import annotations

from palatium_ai.domain.policies.expand_answer import (
    ExpandAnswerPolicy,
    clause_ordinal_from_ask,
    numbered_clauses,
)

_HOLDOUT = (
    "РЕКВИЗИТЫ ЗАКАЗА №А-9041\n"
    "Заказчик — АО «Север».\n"
    "Исполнитель — ИП Ковалёв.\n"
    "Позиция 1: насос НЦ-12, 2 шт, цена 15 400 руб/шт.\n"
    "Позиция 2: уплотнение, 4 шт, цена 890 руб/шт.\n"
    "Срок отгрузки: 14 рабочих дней с оплаты.\n"
)

_STRUCTURED = (
    "# Договор\n\n"
    "## 1. Стороны\n"
    "Поставщик: ООО «Альфа».\n\n"
    "## 2. Предмет\n"
    "Поставка комплектующих.\n\n"
    "## 3. Сроки\n"
    "Срок поставки: 30 календарных дней.\n"
)


def test_clause_ordinal_from_ask_parses_punkt_n() -> None:
    assert clause_ordinal_from_ask("поясни пункт 3") == 3
    assert clause_ordinal_from_ask("п. 2 подробнее") == 2
    assert clause_ordinal_from_ask("раскрой") is None


def test_clause_ordinal_from_ask_parses_razdel_n() -> None:
    """Alive: «что отличается в разделе 5» must resolve ordinal 5, not fall to head/раздел 2."""
    assert clause_ordinal_from_ask("что конкретно отличается в разделе 5") == 5
    assert clause_ordinal_from_ask("section 5 differences") == 5


def test_numbered_clauses_from_holdout_positions() -> None:
    indexed = numbered_clauses(_HOLDOUT)
    assert 1 in indexed
    assert 2 in indexed
    assert 3 not in indexed
    assert "насос" in indexed[1][0]


def test_extractive_punkt_2_returns_that_position() -> None:
    text = ExpandAnswerPolicy.extractive_expand(_HOLDOUT, locale="ru-RU", ask="поясни пункт 2")
    assert "Пункт 2" in text
    assert "уплотнение" in text
    assert "насос" not in text


def test_extractive_missing_punkt_is_honest() -> None:
    text = ExpandAnswerPolicy.extractive_expand(_HOLDOUT, locale="ru-RU", ask="поясни пункт 3")
    assert text == "Такого пункта нет в документе."
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer="кратко",
        expand_answer=text,
        file_body=_HOLDOUT,
        locale="ru-RU",
        ask="поясни пункт 3",
    )
    assert verdict.ok is True


def test_extractive_structured_section_3() -> None:
    text = ExpandAnswerPolicy.extractive_expand(_STRUCTURED, locale="ru-RU", ask="поясни пункт 3")
    assert "Пункт 3" in text
    assert "30 календарных" in text
    assert "Альфа" not in text
