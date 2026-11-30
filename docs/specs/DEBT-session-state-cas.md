# DEBT — запись `SessionState` (`sessions.context`) и её сериализация

- **Владелец:** владелец продукта Palatium AI (решения по SPEC-002 §12 п.1 и по санации истории).
- **Записано:** 2026-11-20.
- **R1 закрыт:** 2026-11-20 (владелец продукта). Тип замка и доказательство — §6.
- **Пересмотр:** 2026-12-20 (или при первом конкурентном инциденте в треде).
- **Статус:** merge-запись **и** compare-and-swap `TurnState` выполняются под одним
  транзакционным advisory-замком треда в Postgres (кросс-процессный, не `asyncio.Lock`).
  Ниже — полный список путей записи, а не выборка.

## 1. Что здесь называется `SessionState`

Долговременное состояние треда между ходами:

| Носитель | Где | Кто пишет |
|---|---|---|
| `sessions.context` (JSONB) | `palatium_ai.sessions` | единственный DB-писатель — `SessionRepository.touch_session` |
| реплики `palatium_ai.dialog_turns` | `PostgresDialogTurnStore` | `append_turn` / `truncate_keeping` / `delete_turns` / `insert_turns` |

Реплики уже были под `pg_advisory_xact_lock`; `sessions.context` — не были. Это и был долг:
«сериализация ходов по треду» заявлялась, но покрывала только `seq`, а не merge JSONB.

## 2. Единственная точка записи контекста в БД

`src/palatium_ai/infrastructure/database/repositories.py:65` `SessionRepository.touch_session`:

- `:88` — `await lock_thread(session, thread_id=thread_id)` — транзакционная
  `pg_advisory_xact_lock(hashtext('palatium.thread'), hashtext(thread_id))`;
- `:89` — `SELECT` строки **после** блокировки;
- `:89-95` — сравнение `context['turn_state']['version']` с `expected_turn_state_version` (CAS);
- `:118` — `entity.context = {**entity.context, **context_patch}` — merge под замком;
- `:120` — `commit` освобождает замок.

Общий модуль ключа: `src/palatium_ai/infrastructure/database/thread_lock.py:30`
(`THREAD_LOCK_NAMESPACE = "palatium.thread"`). Тот же ключ берут писатели реплик
(`infrastructure/memory/dialog_turn_store.py:53,92,162,197`), поэтому `append_turn` и запись
состояния не расходятся между собой.

## 3. Все логические пути записи `sessions.context`

Все они проходят через `SessionService.touch_session` → `SessionStore.touch_session` →
`SessionRepository.touch_session`, то есть под замком из §2. «Ключи» — что именно мержится.

| # | Путь (что пишет) | Файл:строка | Ключи контекста | Под замком |
|---|---|---|---|---|
| 1 | Проекция `TurnState` (конец хода) | `application/services/turn_state_session_repo.py:120` | `turn_state`, `pending_attachment_ids` | да (через порт) |
| 2 | Sticky-clear — снять ожидание файла | `application/services/intent_service.py:281` | `pending_attachment_ids=""` | да |
| 3 | Начало classify-хода | `application/services/intent_service.py:390` | `last_operation`, `last_task_id`, `last_user_text`, `org_id`, `use_memory` | да |
| 4 | classify без результата (ошибка) | `application/services/intent_service.py:433` | `last_*`, `candidate_capabilities`, `requires_mcp`, `escalation_reason` | да |
| 5 | classify завершён | `application/services/intent_service.py:520` | `last_*`, `candidate_capabilities`, `requires_mcp`, `worker` | да |
| 6 | Начало process-хода | `application/services/intent_service.py:626` | `last_*`, `org_id`, `use_memory`, `pending_attachment_ids` | да |
| 7 | Начало process_stream-хода | `application/services/intent_service.py:864` | то же, что №6 | да |
| 8 | Завершение хода (успех/частичный) | `application/services/intent_graph_runner.py:918` | `last_*`, `hitl_card_ids`, `effective_user_text`, `last_critic_summary`, `response_locale` | да |
| 9 | Завершение хода (сбой графа) | `application/services/intent_graph_runner.py:967` | `last_*`, `last_error` | да |
| 10 | HITL: выбор человека | `application/services/intent_hitl_flow.py:128` | `hitl_resume_kind`, `hitl_action_id`, `last_operation` | да |
| 11 | HITL: одобрение качества | `application/services/intent_hitl_flow.py:221` | `last_operation`, `requires_review`, `quality_revision_count`, `approved_content_sha256` | да |
| 12 | HITL: правка ответа | `application/services/intent_hitl_flow.py:291` | `last_operation`, `quality_revision_count` | да |
| 13 | HITL: resume после карточки | `application/services/intent_hitl_flow.py:450` | `last_*`, `pending_tool_approval`, `hitl_card_ids`, `response_locale` | да |
| 14 | HITL: системный отказ инструменту | `application/services/intent_hitl_flow.py:526` | `last_operation`, `last_task_id`, `pending_tool_approval` | да |
| 15 | HITL: ожидание approve инструмента | `application/services/intent_hitl_flow.py:653` | `last_*`, `pending_tool_approval`, `hitl_card_ids` | да |
| 16 | Клиентский PATCH сессии | `presentation/api/routers/sessions.py:181` | whitelisted ключи клиента (`filter_client_context_patch`) | да |
| 17 | Метка последней операции владельца | `presentation/security/ownership.py:99` | `last_operation` | да |

Запись `project_id` / `title` / `status` (`repositories.py:set_project_id/set_title/set_status`)
не трогает `context` и сериализуется строковым UPDATE; в таблицу не входит намеренно.

## 4. Чем это доказано (а не заявлено)

- **Структура:** в `src/` ровно один прямой писатель словаря контекста —
  `tests/unit/test_session_state_write_paths.py::test_no_second_direct_writer_of_the_session_context_exists`
  сканирует дерево и падает на втором `entity.context = ...`.
- **Фуннель:** `test_every_context_patch_caller_goes_through_the_session_port` фиксирует
  whitelist из §3 и требует `touch_session` в каждом файле.
- **Порядок:** `test_touch_session_locks_the_thread_before_the_context_merge` проверяет, что
  первый выполненный оператор — `pg_advisory_xact_lock` с ключом `palatium.thread`, и только
  затем идёт `SELECT`; merge видит строку, прочитанную под замком, и не теряет чужие ключи.
- **Общий ключ с репликами:** `test_turn_rows_and_session_context_share_one_lock_function`
  (один и тот же `lock_thread`).

Тест не эмулирует два потока — он фиксирует, что межпоточная гонка упирается в
БД-блокировку, а не в порядок операторов Python.

## 5. Чего не доказывает фейковый тест на «конкурентный save CAS»

1. **Он проверяет один класс.** `SessionContextTurnStateRepo` — путь №1 из §3; путей записи
   контекста 17. Гонка между №1 и №14 (HITL) или №16 (клиентский PATCH) его не касается —
   их ловит общий замок §2, а не CAS версии.
2. **Фейк сериализован по построению.** In-memory store в тестах выполняет `touch_session`
   атомарно в одном event loop: «конкурентного» interleaving там нет. Поэтому настоящая
   проверка R1 — только на Postgres (§6), фейк остаётся тестом логики версии.
3. **Проверка версии вне транзакции — read-then-write.** `load()` и `touch_session()` в
   сервисе — две разные транзакции. Окно между ними закрывает только проверка **внутри**
   транзакции записи; она и есть R1.
4. **Один зелёный тест не масштабируется на новые пути.** Появится третий писатель
   контекста — CAS-тест останется зелёным. Поэтому структурные тесты §4 обязательны.

## 6. R1 закрыт: CAS версии `TurnState` — под транзакционным замком в Postgres

**Тип замка:** кросс-процессный, `pg_advisory_xact_lock(hashtext('palatium.thread'),
hashtext(thread_id))` (`thread_lock.py`). Замок живёт в Postgres и держится до коммита/отката
транзакции, поэтому сериализует **все** воркеры/соединения, а не только один event loop.
Это не `asyncio.Lock` и не in-process объект.

**Что изменено.** `SessionRepository.touch_session` принимает `expected_turn_state_version`
(`repositories.py:65-120`). После `lock_thread` и `SELECT` (та же транзакция, `:89-95`) версия
`context['turn_state']['version']` сравнивается с ожидаемой; расхождение поднимает
`TurnStateVersionConflictError`, и запись не выполняется. `SessionContextTurnStateRepo.save`
передаёт `expected_version` в порт (`turn_state_session_repo.py:106-140`); предварительный
`load` оставлен как ранний отказ и лог, но доказательством больше не является.
Контракт зафиксирован флагом `TURN_STATE_CAS_UNDER_THREAD_LOCK = True`
(`domain/ports/turn_state.py:81`), который читает гейт `--apply` санации.

**Доказательство (интеграция, реальный Postgres):**
`tests/integration/test_turn_state_cas_concurrency.py`

| Тест | Что измеряет | Результат |
|---|---|---|
| `test_two_concurrent_saves_...exactly_one_winner` | Два `save` с одним `expected_version`, каждый читает снимок «до гонки» (как в проде) | ровно 1 успех + 1 конфликт; версия 1; документ победителя цел |
| `test_the_thread_lock_is_transaction_scoped_...` | `pg_try_advisory_xact_lock` из второго соединения при занятом ключе | `false` для того же треда, `true` для чужого; после коммита — `true` |
| `test_sanitation_and_the_turn_write_queue_on_the_same_thread_lock` | `delete_turns` и `touch_session` при занятом ключе | обе операции ждут, после освобождения проходят; `TurnState` не переписан |

**Контрольный прогон (red без фикса):** при отключённой проверке версии внутри транзакции
первый тест падает — два победителя, `version=1` у обоих, документ одного хода потерян.
С фиксом — зелёный. Это и есть разница между «зелёным тестом» и доказательством.

**Покрытие замком (все писатели):** пути №1–№17 из §3 идут через
`SessionRepository.touch_session` (единственный DB-писатель `sessions.context`) и берут тот же
ключ. Писатели реплик (`append_turn` / `truncate_keeping` / `delete_turns` / `insert_turns`)
берут его же через `lock_thread`. Санация проверяет сохранность `TurnState` дважды: до
удаления — `apply_refusals` (anchors `TurnState.requirements[].source_turn_id`), после —
`deletion.preserves_context` (`context_digest_before == context_digest_after`), иначе откат.

**Предусловие окна выкатки:** `HistorySanitationService.apply`/`apply_refusals` отказывают,
пока `r1_closed=False` (`history_sanitation.py:276-281`); CLI передаёт
`TURN_STATE_CAS_UNDER_THREAD_LOCK`. Значение `True` допустимо **только** пока интеграционный
тест выше зелёный на реальном Postgres; понижение флага — это возврат долга, а не настройка.

**Остаточный, более узкий долг:** проверка версии не покрывает конфликт между `turn_state`
и писателями, которые версию не читают (клиентский PATCH, sticky-clear). Они пишут другие
ключи и merge под замком их не теряет; но если два хода пишут **разные** ключи, конфликта
версий не будет — это ожидаемо, ключи не пересекаются.

- **Владелец R1:** владелец продукта Palatium AI.
- **Закрыт:** 2026-11-20.
- **Критерий приёмки:** интеграционный прогон на Postgres (две транзакции, один `thread_id`)
  даёт ровно один успешный `save` и один `TurnStateVersionConflictError` — закреплено
  тестом с маркером `integration`, а не фейком.

## 7. Писатели checkpointer: что замок треда не покрывает (честный перечень)

| Носитель | Кто пишет | Ключ сериализации | Замок `palatium.thread` |
|---|---|---|---|
| `sessions.context` (JSONB) | `SessionRepository.touch_session` — 17 логических путей §3 | `thread_id` | **да** |
| `dialog_turns` | `PostgresDialogTurnStore.append_turn` / `truncate_keeping` / `delete_turns` / `insert_turns` | `thread_id` | **да** |
| LangGraph `checkpoints` / `checkpoint_blobs` / `checkpoint_writes` | `AsyncPostgresSaver` внутри хода (`infrastructure/memory/checkpointer.py`) | `{thread_id}:{task_id}` (`orchestration/run_config.py:31`) | **нет — и не нужен** |
| те же таблицы, retention | `CheckpointerRetentionHandler` (`infrastructure/retention/checkpointer_handler.py`) | неактивные `conversation_id` по cutoff + orphan-ключи | **нет** (отдельный job, не тред) |

Почему checkpointer вне замка — это не пробел, а его контракт: ключ включает `task_id`, поэтому
два хода физически не пишут одну строку чекпоинта, а HITL-resume продолжает **тот же**
`task_id`. Это измерено `tests/integration/test_turn_state_checkpoint_scope.py`: новый ход
читает пустой чекпоинт-тред. Если кто-то сделает ключ общим между ходами, тест покраснеет —
тогда §7 станет ложью, а замок придётся распространить и на чекпоинтер.

Retention-удаление чекпоинтов идёт по условию «сессия неактивна дольше окна», а не по живому
ходу; оно не претендует на строки активного треда. Санация истории не читает и не пишет
чекпоинтер вовсе — её область: `dialog_turns` + проверка `sessions.context`.

