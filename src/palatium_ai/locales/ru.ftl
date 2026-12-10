# Palatium AI — user-facing copy for machine reason codes (ADR 0020, SPEC-007).
#
# This is a catalog of *guarantees*: the copy a turn owes when a model call is not
# allowed or not left (budget exhausted, refusal, measured coverage, repeat fuse).
# Conversation itself is written by the model; these lines are system text.
#
# Format: Fluent (fluent.runtime). Placeables are `{ $name }`; the runtime adapter
# `application/i18n.py` projects them onto the shipped Python `{name}` templating, so
# a template that is also matched against earlier answers (copy_template.py) keeps
# working. A message may select on `$formality` (unset/formal/informal).
#
# Parity contract: `en` is the canonical locale and must carry every key; other
# locales fall back per key to `en`. See docs/specs/i18n.md.

mcp_empty_result = По запросу ничего не найдено.

mcp_tool_error = Не удалось получить данные. Попробуйте позже.

sed_auth_required = Связь с СЭД прервалась: срок действия доступа истёк или он не передан. Подключитесь к СЭД заново и повторите запрос — поиск и карточки снова станут доступны.

sed_forbidden = В СЭД у вашей учётной записи нет прав на эту операцию. Уточните права у администратора СЭД.

sed_not_found = В СЭД такого объекта нет — проверьте номер, дату или название и уточните запрос.

sed_request_invalid = СЭД отклонил параметры запроса. Уточните формулировку и повторите.

sed_unavailable = СЭД сейчас не отвечает, поэтому данные оттуда я не получил. Повторите запрос позже — часть вопросов можно решить по приложенным файлам.

sed_write_failed = СЭД не принял изменение — документ не изменён. Повторите позже или проверьте карточку в СЭД.

sed_write_unconfirmed = Отправка в СЭД прошла, но подтверждения результата нет: не утверждаю, что изменение применилось. Проверьте карточку в СЭД прежде чем повторять.

mcp_server_unavailable = Модуль корпоративного поиска временно недоступен. Попробуйте позже или уточните запрос — часть вопросов можно решить без внешней базы.

mcp_server_unavailable_with_files = Модуль корпоративного поиска временно недоступен, поэтому в корпоративной базе я сейчас не ищу. Могу проанализировать файлы, приложенные к этому сообщению.

connector_not_connected = Этот сервис не подключён к вашему аккаунту, поэтому действие я не выполняю и результат выдумывать не стану. Подключите аккаунт в разделе «Плагины» — после этого инструмент станет доступен.

connector_expired = Доступ к этому сервису больше не действует: связь с аккаунтом истекла. Нужно переподключить аккаунт в разделе «Плагины» — до этого инструмент не вызывается.

connector_not_configured = Этот сервис не настроен администратором развёртывания, поэтому инструмент недоступен. Обратитесь к администратору Palatium.

connector_unavailable = Инструменты этого сервиса ещё не опубликованы в этом развёртывании, поэтому действие я выполнить не могу. Повторите позже или сообщите администратору.

attachment_text_unavailable = Не удалось извлечь текст из приложенного файла. Попробуйте загрузить другой формат или проверьте качество скана.

grounding_required_no_evidence = После поиска по запрошенным полям в просмотренных фрагментах источника подтверждения не найдено. Не утверждаю отсутствующих данных — уточните поле или приложите другой файл.

grounding_required_field_absent_document = Документ прочитан полностью: искомые поля в нём не указаны — { $fields }. Подтверждения в документе нет.

grounding_required_field_absent_partial = Просмотрена не вся часть документа: искомые поля в ней не найдены — { $fields }. Об отсутствии в документе не утверждаю — уточните поле или приложите другой файл.

coverage_read_pages = Прочитано: { $read } из { $total } страниц.

coverage_partial_document = Просмотрена часть документа.

citation_source_unnamed = файл №{ $number }

budget_exhausted_honest_exit = Не успел проверить ответ по источнику: ход остановлен по лимиту вызовов. Непроверенного не утверждаю — ниже только то, что подтверждено, и чего не хватило.

budget_exhausted_greeting =
    { $formality ->
        [informal] Привет! Я на связи.
       *[formal] Здравствуйте! Я на связи.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] Привет, { $name }! Я на связи.
       *[formal] Здравствуйте, { $name }! Я на связи.
    }

social_continuation = Я на связи.

repeat_suppressed = Я повторяю тот же ответ на тот же запрос — это сбой с моей стороны. Уточните, что изменить: содержание, формат или источник.

budget_exhausted_missing = Чего не хватило: { $items }

clarification_source_required = Для ответа нужен источник: приложите файл или укажите документ, где это подтверждено.

clarification_dialog_withheld = Сейчас не вижу историю этого диалога, поэтому пересказывать её по памяти не буду. Повторите запрос — или уточните, какой фрагмент нужен.

budget_exhausted_intent_unknown = Не успел определить, что от меня требуется: ход остановлен по лимиту вызовов до первого шага. Повторите запрос — продолжу с этого места.

budget_exhausted_missing_intent = понимания задачи

budget_exhausted_capability_intro = Могу помочь так:

budget_exhausted_capability_documents = разобрать приложенный документ и ответить по нему с цитатами

budget_exhausted_capability_search = найти информацию в корпоративных системах, когда доступ к ним открыт

budget_exhausted_capability_memory = запомнить подтверждённые факты о вас между сессиями

budget_exhausted_capability_clarify = уточнить запрос, если для ответа не хватает данных

grounded_summary_title = Что подтверждено источником

grounded_partial_title = Ответ неполный: проверено частично

grounded_summary_body = Подтверждённых пунктов: { $findings }.

grounded_missing_line = Чего не хватило: { $items }

grounded_absent_title = Поле в документе не указано

grounded_absent_line = В документе не указано: { $items }

grounded_partial_absence_title = В просмотренной части не найдено

grounded_partial_absence_line = В просмотренной части документа не найдено: { $items }

provenance_unverified = Ответ без подтверждения во внешних источниках.

grounded_kind_fact = Факты

grounded_kind_risk = Риски

grounded_kind_violation = Нарушения

grounded_kind_recommendation = Рекомендации

grounded_kind_gap = Пробелы в документе

lead_document_analysis = Понял: нужен разбор приложенного документа. Проверяю текст и собираю подтверждённые пункты.

lead_document_generic = Понял задачу. Разбираюсь с материалами и собираю ответ.

lead_search = Понял: нужен поиск по корпоративным системам. Ищу источники.

lead_plan = Понял: нужен план действий. Собираю шаги.

lead_comparison = Понял: нужно сравнение. Сопоставляю объекты по признакам.

off_graph_attachment_analysis_empty = Анализ вложения завершён, но подробностей получить не удалось.

off_graph_attachment_indexed = Вложение проиндексировано в базу знаний.

off_graph_attachment_restored = Вложение восстановлено из карантина.

off_graph_memory_saved = Запись сохранена в память.

off_graph_memory_forgotten = Запись удалена из памяти.

off_graph_memory_cleared = Память очищена; граф будет обновлён в фоне.

# P1-1: clear упёрся в страницу тредов — фраза не должна читаться как полное стирание.
off_memory_cleared_partial = Память очищена для { $limit } последних активных тредов; более старые треды вне области этого действия.

off_graph_memory_verified = Факт подтверждён и будет использоваться как достоверный.

off_graph_memory_rejected = Факт отклонён: запись помечена как недостоверная и не будет использоваться как факт.

off_graph_memory_extraction_queued = Извлечение фактов из диалога поставлено в очередь.

off_graph_skill_created = Навык «{ $skill }» создан.

off_graph_skill_updated = Навык «{ $skill }» обновлён.

off_graph_skill_deleted = Навык «{ $skill }» удалён.

off_graph_skill_managed = Управление навыком завершено.

off_graph_code_executed = Python Run завершён.

off_graph_code_execute_result = Запуск Python: { $outcome }{ $detail }

# ── Identity (SPEC-005 §4/§7, I8). SED default register is «вы» (P3b): ``unset`` and
# ── the Fluent default (`*`) select formal. Informal only when the user wrote «ты»
# ── (C4 evidence → TurnState.address_formality=informal). Slot *questions* live in
# ── domain/memory/profile_slots.py (resolver recognition).
identity_name_stated =
    { $formality ->
        [informal] Тебя зовут { $name }.
       *[formal] Вас зовут { $name }.
    }

identity_name_restated =
    { $formality ->
        [informal] Помню, тебя зовут { $name }. Что нужно сделать?
       *[formal] Помню, вас зовут { $name }. Что нужно сделать?
    }

identity_location_stated =
    { $formality ->
        [informal] Ты живёшь в { $location }.
       *[formal] Вы живёте в { $location }.
    }

identity_correction_ack =
    { $formality ->
        [informal] Извини, я ошибся — { $statement }
       *[formal] Извините, я ошибся — { $statement }
    }

#: Preference ack after «обращайся по имени» (P3b) — no ты/вы pronoun.
address_preference_ack = Хорошо, { $name }.
assumption_based_on = Ответ основан на допущении.
# Почему ответ дан с допущением (закрытый код → одна фактическая строка, ADR 0023).
assumption_basis_optional_retrieval_empty = Поиск по доступным источникам ничего не нашёл.
assumption_basis_grounding_none_empty = Проверка по внешним источникам для этого вопроса не выполнялась.
assumption_basis_clarify_demoted_unjustified = Ответ дан без уточняющего вопроса.
