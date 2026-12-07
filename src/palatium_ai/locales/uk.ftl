# Ukrainian catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Keys missing here fall back to the script family's shipped language (Cyrillic → ru),
# which is what this locale received before the catalog existed. `scripts/i18n_translate.py`
# fills the rest and keeps the needs-review marker; CI parity never treats it as reviewed.

budget_exhausted_greeting =
    { $formality ->
        [informal] Привіт! Я на зв'язку.
       *[formal] Вітаю! Я на зв'язку.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] Привіт, { $name }! Я на зв'язку.
       *[formal] Вітаю, { $name }! Я на зв'язку.
    }

social_continuation = Я на зв'язку.

identity_name_stated =
    { $formality ->
        [informal] Тебе звати { $name }.
       *[formal] Вас звати { $name }.
    }

identity_location_stated =
    { $formality ->
        [informal] Ти живеш у { $location }.
       *[formal] Ви живете в { $location }.
    }

address_preference_ack = Добре, { $name }.

provenance_unverified = Відповідь без підтвердження у зовнішніх джерелах.
assumption_based_on = Відповідь ґрунтується на припущенні.
assumption_basis_optional_retrieval_empty = Пошук у доступних джерелах нічого не знайшов.
assumption_basis_grounding_none_empty = Перевірка за зовнішніми джерелами для цього питання не виконувалася.
assumption_basis_clarify_demoted_unjustified = Відповідь надано без уточнювального питання.
clarification_source_required = Для відповіді потрібне джерело: долучіть файл або вкажіть документ, де це підтверджено.

coverage_read_pages = Прочитано: { $read } з { $total } сторінок.

coverage_partial_document = Переглянуто частину документа.
