# Belarusian catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Keys missing here fall back to the script family's shipped language (Cyrillic → ru).

budget_exhausted_greeting =
    { $formality ->
        [informal] Прывітанне! Я на сувязі.
       *[formal] Вітаю! Я на сувязі.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] Прывітанне, { $name }! Я на сувязі.
       *[formal] Вітаю, { $name }! Я на сувязі.
    }

social_continuation = Я на сувязі.

identity_name_stated =
    { $formality ->
        [informal] Цябе завуць { $name }.
       *[formal] Вас завуць { $name }.
    }

identity_location_stated =
    { $formality ->
        [informal] Ты жывеш у { $location }.
       *[formal] Вы жывяце ў { $location }.
    }

address_preference_ack = Добра, { $name }.

provenance_unverified = Адказ без пацверджання ў знешніх крыніцах.
assumption_based_on = Адказ заснаваны на дапушчэнні.
assumption_basis_optional_retrieval_empty = Пошук па даступных крыніцах нічога не знайшоў.
assumption_basis_grounding_none_empty = Праверка па знешніх крыніцах для гэтага пытання не выконвалася.
assumption_basis_clarify_demoted_unjustified = Адказ дадзены без удакладняльнага пытання.
clarification_source_required = Для адказу патрэбна крыніца: далучыце файл або ўкажыце дакумент, дзе гэта пацверджана.

coverage_read_pages = Прагледжана: { $read } з { $total } старонак.

coverage_partial_document = Прагледжана частка дакумента.
