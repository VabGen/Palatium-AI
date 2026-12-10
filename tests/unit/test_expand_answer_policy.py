"""Expand over a file must elaborate conditions, not retell the prior passport."""

from __future__ import annotations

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
    "Основные условия договора\n"
    "ООО «Альфа» и ООО «Бета».\n"
    "поставка комплектующих.\n"
    "30 календарных дней.\n"
    "0,1 % в день, но не более 10 % суммы.\n"
    "Минск.\n"
    "до 31.12.2027.\n"
)

_RETELL = (
    "Паспорт договора\n"
    "Тип документа: Договор поставки (синтетический).\n"
    "Стороны: ООО «Альфа» и ООО «Бета».\n"
    "Предмет: Поставка комплектующих.\n"
    "Срок действия: до 31.12.2027.\n"
    "Срок поставки: 30 календарных дней.\n"
    "Ответственность за просрочку: 0,1 % в день, но не более 10 % суммы.\n"
    "Спорный суд: Минск.\n"
)

_ELABORATED = (
    "Срок поставки 30 календарных дней означает, что отгрузка должна уложиться "
    "в этот календарный интервал, указанный в тексте договора.\n"
    "Ответственность 0,1 % в день начисляется за каждый день просрочки и "
    "ограничена потолком «не более 10 % суммы» — дальше пеня по тексту не растёт.\n"
    "Спорный суд: Минск — споры рассматриваются там, как написано в договоре.\n"
    "Срок действия: до 31.12.2027.\n"
)

_ENGLISH_EXPAND = (
    "Parties: Alfa LLC and Beta LLC. Delivery in 30 calendar days. Penalty 0.1% per day capped at 10%. Court of Minsk."
)


def test_passport_retell_fails_expand_gate() -> None:
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=_RETELL,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.near_duplicate_of_prior is True or not verdict.grew or "invent_frame" in verdict.violations
    assert verdict.ok is False
    assert verdict.repair_hint().startswith("EXPAND_REPAIR:")


def test_file_grounded_elaboration_passes() -> None:
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=_ELABORATED,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.grew is True
    assert verdict.near_duplicate_of_prior is False
    assert verdict.hedge_phrases == ()
    assert verdict.locale_ok is True
    assert verdict.ok is True
    assert verdict.violations == ()


def test_hedge_phrases_fail_closed() -> None:
    inventing = _ELABORATED + "\nОбычно в таких договорах также содержится условие о форс-мажоре."
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=inventing,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.hedge_phrases
    assert "hedge" in verdict.violations
    assert verdict.ok is False


def test_english_expand_in_russian_thread_fails_locale() -> None:
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=_ENGLISH_EXPAND,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.locale_ok is False
    assert "locale_mismatch" in verdict.violations
    assert verdict.ok is False


def test_focused_clause_expand_may_be_shorter_than_prior() -> None:
    """«поясни пункт 3» elaborates one condition — need not outgrow a full prior brief."""
    answer = "В пункте 3 речь идет о сроке поставки. Согласно тексту договора, срок поставки составляет 30 календарных дней."
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.near_duplicate_of_prior is False
    assert "not_grew" not in verdict.violations
    assert verdict.ok is True


def test_roles_from_file_are_not_outside_file_or_invent_frame() -> None:
    """Party labels that appear in the fence must not trip invent_frame / outside_file."""
    answer = (
        "Поставщик ООО «Альфа» обязан поставить комплектующие за 30 календарных дней. "
        "Покупатель ООО «Бета» платит пеню 0,1 % в день, потолок не более 10 % суммы. "
        "Спорный суд: Минск — споры рассматриваются там, как написано в договоре."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert "invent_frame" not in verdict.violations
    assert "outside_file" not in verdict.violations
    assert verdict.ok is True


def test_extractive_expand_passes_inspect() -> None:
    extractive = ExpandAnswerPolicy.extractive_expand(_FILE, locale="ru-RU")
    assert "Раскрытие" in extractive or "условий" in extractive
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=extractive,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert verdict.ok is True


def test_date_in_file_covers_month_year_tokens() -> None:
    answer = (
        "Срок действия до 31 декабря 2027 года. "
        "Пеня 0,1 % в день, потолок не более 10 % суммы. "
        "Стороны ООО «Альфа» и ООО «Бета», поставка комплектующих за 30 календарных дней."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert "декабря" not in (verdict.outside_file_tokens_sample or ())
    assert "года" not in (verdict.outside_file_tokens_sample or ())


def test_section_chrome_binders_are_not_outside_file() -> None:
    """Writer section labels around file facts must not fail outside_file."""
    answer = (
        "Стороны договора: ООО «Альфа» и ООО «Бета». "
        "Финансовые и правовые условия: пеня 0,1 % в день, потолок не более 10 % суммы. "
        "Подсудность: спорный суд Минск. Срок поставки 30 календарных дней."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
    )
    assert "outside_file" not in verdict.violations


def test_numbered_fragments_and_degraded_are_file_quotes() -> None:
    numbered = ExpandAnswerPolicy.numbered_fragments(_FILE, limit=3)
    assert numbered.startswith("[1] ")
    assert "[2] " in numbered
    degraded = ExpandAnswerPolicy.degraded_answer(_FILE, locale="ru-RU")
    assert "Углубление недоступно" in degraded
    assert "ООО «Альфа»" in degraded or "Альфа" in degraded
    assert degraded.splitlines()[1].startswith("1. ")
    assert "[1]" not in degraded


def test_ask_ranks_penalty_clause_over_header() -> None:
    """Deepen on «неустойка» must not dump the title block as fragment [1]."""
    long_file = (
        "ДОГОВОР ОКАЗАНИЯ УСЛУГ № 15/2026\n"
        "г. Минск, 15 января 2026 г.\n"
        "ЗАО «Альянс» — Поставщик.\n"
        "ООО «Ромашка» — Заказчик.\n"
        "Предмет: оказание услуг на сумму 5000 рублей.\n"
        "За просрочку оплаты установлена неустойка 0,1 % от суммы за каждый день.\n"
        "За непредоставление ЭСЧФ Поставщик уплачивает штраф 10 % стоимости услуг.\n"
        "При форс-мажоре свыше 3 месяцев сторона вправе расторгнуть договор.\n"
    )
    lines = ExpandAnswerPolicy.select_lines(long_file, ask="раскажи подробнее про неустойку", limit=4)
    joined = "\n".join(lines)
    assert "неустойка" in joined.casefold()
    assert "ДОГОВОР ОКАЗАНИЯ" not in joined
    # Sparse hit may include ±1 neighbors for clause context — still not the title.
    assert any("штраф" in line.casefold() or "предмет" in line.casefold() for line in lines)


def test_focused_deepen_over_prior_sketch_is_not_near_duplicate() -> None:
    """Prior already named the penalty — deepen may reuse those tokens if file-bound."""
    prior = (
        "Ответственность и риски\n"
        "Неустойка: при просрочке — 0,1 % от суммы за каждый день [6].\n"
        "Штраф за ЭСЧФ: 10 % стоимости услуг [7].\n"
    )
    answer = (
        "Неустойка 0,1 % от суммы начисляется за каждый день просрочки оплаты, "
        "сроков оказания услуг или устранения недостатков — как записано в договоре. "
        "Дальше по тексту пеня ограничена условиями этого пункта."
    )
    file_body = (
        "ДОГОВОР ОКАЗАНИЯ УСЛУГ\n"
        "За просрочку оплаты, сроков оказания услуг или устранения недостатков "
        "установлена неустойка 0,1 % от суммы за каждый день просрочки.\n"
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior,
        expand_answer=answer,
        file_body=file_body,
        locale="ru-RU",
        ask="раскажи подробнее про неустойку",
    )
    assert "near_duplicate" not in verdict.violations
    assert verdict.ok is True


def test_topic_degraded_uses_living_extractive_not_unavailable_banner() -> None:
    long_file = (
        "ДОГОВОР ОКАЗАНИЯ УСЛУГ № 15/2026\nг. Минск\nЗа просрочку оплаты установлена неустойка 0,1 % от суммы за каждый день.\n"
    )
    text = ExpandAnswerPolicy.degraded_answer(
        long_file,
        locale="ru-RU",
        ask="подробнее про неустойку",
    )
    assert "Углубление недоступно" not in text
    assert "неустойка" in text.casefold()
    assert "По вашему вопросу" in text
    assert "\n- " in text or any(line.startswith("- ") for line in text.splitlines())
    assert "[1]" not in text


def test_focused_extractive_caps_and_dedupes_clause_wall() -> None:
    """Challenge ask must not dump the whole contract as one wall of quotes."""
    long_file = (
        "1.1. Предмет: услуги.\n"
        "1.3. Срок: 05.11.2026.\n"
        "2.1. Цена 3000 рублей.\n"
        "4.4. Срок уведомления о сбоях ЭСЧФ — 3 рабочих дня; штраф 10 %.\n"
        "4.4. Срок уведомления о сбоях ЭСЧФ — 3 рабочих дня; штраф 10 %.\n"
        "5.1. Форс-мажор.\n"
    )
    ask = "а зачем ты добавил пункт Срок уведомления о сбоях ЭСЧФ (п. 4.4) они же одинаковые"
    text = ExpandAnswerPolicy.extractive_expand(long_file, locale="ru-RU", ask=ask)
    # The ask names «п. 4.4», so the policy takes the single-clause path and its header is
    # «Пункт 4 из файла:» (clause_ordinal_from_ask) — the focused-ask header is not used.
    assert "Пункт 4 из файла" in text
    assert "4.4" in text or "ЭСЧФ" in text
    # Dedup: identical 4.4 line once; focused cap keeps the answer short.
    assert text.count("4.4. Срок уведомления") == 1
    item_lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert 1 <= len(item_lines) <= 3
    assert "1.1. Предмет" not in text or len(item_lines) <= 3


# --- outside_file false positives (L18/L25, P9.2) --------------------------------
# Two classes tripped the gate on an honest answer and turned it into a quote dump:
# the user's own ask words, and a date written in another notation. Both must pass,
# while a genuinely new figure or date must keep failing (the gate is not weakened).

_ASK_DOCS = "сделай полный разбор приложенных документов и передай суть"


def test_ask_words_are_not_outside_file() -> None:
    """The user's own phrasing («полный разбор») is not an invented file fact."""
    answer = (
        "Полный разбор приложенных документов по существу: "
        "стороны ООО «Альфа» и ООО «Бета», поставка комплектующих за 30 календарных дней. "
        "Пеня 0,1 % в день, потолок не более 10 % суммы, спорный суд Минск."
        "Суть условий та же, что в тексте договора."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
        ask=_ASK_DOCS,
    )
    assert "outside_file" not in verdict.violations
    assert verdict.ok is True


def test_ask_words_do_not_license_answer_numbers() -> None:
    """Ask vocabulary is excused; an ask *number* must not cover an invented amount."""
    answer = (
        "Полный разбор приложенных документов: поставка комплектующих за 15 календарных дней. "
        "Пеня 0,1 % в день, потолок не более 10 % суммы, спорный суд Минск."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=_PRIOR,
        expand_answer=answer,
        file_body=_FILE,
        locale="ru-RU",
        ask="сделай полный разбор за 15 дней",
    )
    assert "outside_file" in verdict.violations


def test_date_in_another_notation_is_the_same_date() -> None:
    """«3 февраля 2026» in the fence and «03.02.2026» in the answer are one date."""
    fence = (
        "ДОГОВОР ПОСТАВКИ № ДП-12/2026\n"
        "г. Минск, 3 февраля 2026 года\n"
        "Поставка партиями в течение 5 рабочих дней по заявке Покупателя.\n"
        "Оплата в течение 20 банковских дней с даты приёмки партии.\n"
        "За просрочку оплаты начисляется пеня 0,15 % за каждый день просрочки.\n"
    )
    prior = "Договор поставки № ДП-12/2026 от 3 февраля 2026 года. Поставка партиями. [1]"
    answer = (
        "Договор поставки № ДП-12/2026 заключён 03.02.2026 в Минске. "
        "Поставка идёт партиями в течение 5 рабочих дней по заявке Покупателя, "
        "оплата — в течение 20 банковских дней с даты приёмки партии. "
        "За просрочку оплаты начисляется пеня 0,15 % за каждый день просрочки."
    )
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior,
        expand_answer=answer,
        file_body=fence,
        locale="ru-RU",
        ask="сделай полный разбор файла",
    )
    assert "outside_file" not in verdict.violations
    assert verdict.ok is True


def test_other_date_notation_of_a_new_date_still_fails() -> None:
    """A date the fence does not have stays outside, whatever its notation."""
    fence = "ДОГОВОР ПОСТАВКИ\nг. Минск, 3 февраля 2026 года\nПоставка в течение 5 рабочих дней.\n"
    prior = "Договор поставки от 3 февраля 2026 года, поставка 5 рабочих дней. [1]"
    answer = "Договор поставки заключён 05.03.2027 в Минске. Поставка идёт в течение 5 рабочих дней по заявке Покупателя."
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior,
        expand_answer=answer,
        file_body=fence,
        locale="ru-RU",
    )
    assert "outside_file" in verdict.violations


def test_new_amount_in_a_range_still_fails() -> None:
    """A range may reuse fence numbers; a run the fence never has is an invention."""
    fence = "ДОГОВОР ПОСТАВКИ\nПункт 1. Поставка в течение 5 рабочих дней.\n"
    prior = "Поставка в течение 5 рабочих дней по пункту 1. [1]"
    answer = "Поставка по пункту 1 идёт в течение 1-7 рабочих дней по заявке Покупателя."
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior,
        expand_answer=answer,
        file_body=fence,
        locale="ru-RU",
    )
    assert "outside_file" in verdict.violations


def test_degraded_banner_has_no_internal_vocabulary() -> None:
    """The honest fallback must not print internal words the L grader bans.

    Same stems as ``agent_l/grader.py`` JARGON_TERMS — restated here because the domain
    layer may not import the eval application layer.
    """
    banned = ("черновик", "фрагмент", "служебн")
    for locale in ("ru-RU", "en-US", "uk-UA"):
        banner = ExpandAnswerPolicy.degraded_markers()
        assert banner, locale
        for marker in banner:
            lowered = marker.casefold()
            assert not any(term in lowered for term in banned), (locale, marker)
