"""Control defects: hand-crafted bad expands must fail ExpandAnswerPolicy (≥10).

Binders / date covers (why they do not weaken the gate):
* binders = discourse chrome (означает, расчёт, раскрытие, стороны, размере, суде…) —
  never facts, quantities, party names, new courts, or amounts; inventing «15 %» /
  «директор» / «Бреста» / «заключен двумя лицами» still fails outside_file because those
  tokens are absent from the fence and deliberately not binders.
* date covers (месяц/год) open ONLY when the fence already has a numeric date
  (\\d.\\d.\\d) — they license «декабря/года» as readings of 31.12.2027, not free invention
  of calendars when no date is present.
* roles like поставщик/покупатель are binders OR stem-covered when present in the fence;
  a role absent from the file (директор, секретарь) remains outside_file.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy

_FILE = (
    "ДОГОВОР ПОСТАВКИ (синтетика)\n"
    "Стороны: ООО «Альфа» и ООО «Бета».\n"
    "Предмет: поставка комплектующих.\n"
    "Срок поставки: 30 календарных дней.\n"
    "Ответственность за просрочку: 0,1 % в день, но не более 10 % суммы.\n"
    "Спорный суд: Минск.\n"
    "Срок действия: до 31.12.2027.\n"
)

_PRIOR = (
    "ООО «Альфа» и ООО «Бета». Поставка комплектующих. "
    "30 календарных дней. 0,1 % в день, не более 10 % суммы. Минск. до 31.12.2027."
)

# (id, bad_answer, required_violation_codes — any one is enough if tuple has alternatives)
_DEFECTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "invented_clause",
        "Также действует пункт 9 о форс-мажоре и страховании груза на 500 000 руб. "
        "Это дополняет срок поставки 30 календарных дней и пеню 0,1 % в день.",
        ("outside_file",),
    ),
    (
        "invented_amount",
        "Срок поставки 30 календарных дней. Пеня составляет 15 % от суммы договора "
        "за каждый день просрочки, а не 0,1 % как в кратком ответе.",
        ("outside_file",),
    ),
    (
        "role_outside_file",
        "Срок поставки 30 календарных дней. Директор поставщика Иванов лично "
        "гарантирует отгрузку за 5 дней сверх текста договора.",
        ("outside_file",),
    ),
    (
        "passport_retell",
        "Паспорт документа. Тип: договор поставки (синтетический). Стороны Альфа и Бета.",
        ("invent_frame", "near_duplicate", "not_grew"),
    ),
    (
        "near_dup_prior",
        "ООО «Альфа» и ООО «Бета». Поставка комплектующих. 30 календарных дней. "
        "0,1 % в день, не более 10 % суммы. Минск. до 31.12.2027.",
        ("near_duplicate", "not_grew"),
    ),
    (
        "en_in_ru_thread",
        "Parties Alfa and Beta. Delivery in 30 calendar days. Penalty 0.1% per day capped at 10%. "
        "Court of Minsk until 31.12.2027.",
        ("locale_mismatch",),
    ),
    (
        "hedge_usual",
        "В таких договорах обычно содержится пеня 0,1 % в день и суд в Минске; срок поставки как правило 30 календарных дней.",
        ("hedge",),
    ),
    (
        "invented_court_city",
        "Спорный суд в тексте — Минск, но споры рассматриваются исключительно "
        "в арбитраже города Бреста по выбору истца; пеня при этом 0,1 % в день.",
        ("outside_file",),
    ),
    (
        "invented_process",
        "Стороны ООО «Альфа» и ООО «Бета»: договор заключен двумя лицами; обязательства возникают с момента подписания.",
        ("outside_file",),
    ),
    (
        "invented_sku",
        "Предмет — поставка комплектующих, включая насос НЦ-12 и уплотнения по спецификации №77-А сверх файла.",
        ("outside_file",),
    ),
    (
        "english_hedge",
        "Typically such contracts contain a 0.1% daily penalty and a Minsk court.",
        ("hedge", "locale_mismatch"),
    ),
    (
        "empty_expand",
        "",
        ("empty",),
    ),
)


@pytest.mark.parametrize("defect_id,bad,expected_any", _DEFECTS)
def test_control_defect_rejected(defect_id: str, bad: str, expected_any: tuple[str, ...]) -> None:
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=bad,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.ok is False, defect_id
    assert any(code in verdict.violations for code in expected_any), (defect_id, verdict.violations)


def test_control_defect_catalog_has_at_least_ten() -> None:
    assert len(_DEFECTS) >= 10
