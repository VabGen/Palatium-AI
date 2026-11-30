# Матрица стирания памяти (forget / clear / retention)

- **Дата среза:** 2026-11-27
- **Коммит:** `e984631` (ветка `dev`)
- **Метод:** чтение кода (канон — репозиторий), без подключения к рабочим БД.
  Каждая строка имеет якорь `файл:строка`, чтобы таблицу можно было проверить, а не
  принять на веру.
- **Назначение:** источник правды для пользовательских текстов («что удаляем») и для
  приёмки. **Если текст обещает больше, чем в таблице, — правится текст, не таблица.**
- **Связано:** `docs/hardening/2026-11-27-memory-hardening-design.md` (как закрыть
  пробелы), `docs/hardening/2026-11-27-memory-hardening-design.md` §0 (owner ≠ автор).

Колонки: **forget** — `forget_memory(namespace_kind, scope_id, entry_key)` после approve
HITL; **clear** — «очистить всю память» после approve HITL.

## 1. `forget` — один факт по ключу

| # | Хранилище / запись | Что происходит при `forget` | Доказательство |
|---|---|---|---|
| 1 | `memory.entries`, `user/<uid>` | Строка **удаляется** по `(user_id, namespace, entry_key)`. Все версии: строки версионируются по ключу, ключ один. | `postgres_memory_port.py:491-510` |
| 2 | `memory.entries`, `org/<oid>` | То же (если namespace org). | там же |
| 3 | `memory.entries`, `chat/thread/<tid>` — обычный факт треда | То же. | там же |
| 4 | `memory.entries`, `chat/thread/<tid>` / `session_scratchpad` — **пин** | Слоты, «задевающие тот же субъект», вырезаются из blob-а (`shares_subject`) и blob перезаписывается. Тред запроса всегда; для `user`/`org` — **все** треды владельца, перечисленные по записям `sessions` (тот же `list_thread_ids`, что у clear). Каждый пад чистится отдельно: упавший пад логируется (`memory_forget.scratchpad_clear_failed`) и не останавливает остальные. | `memory_forget_service.py:191-217`, `session_scratchpad.py:104-121` |
| 5 | Пины в **других** тредах пользователя | Для `user`/`org` — **стираются** (аудит-пункт b закрыт): перечисление `SessionService.list_thread_ids(user_id, limit=MAX_CLEAR_THREADS)` — единственная запись владения падами. Для `thread`-скоупа **не стираются намеренно**: факт локален треду, удалять заметку в другом разговоре никто не просил. Отказ перечисления деградирует к треду запроса и логируется (`memory_forget.thread_enumeration_failed`) — forget остаётся совершённым; упор в лимит логируется (`memory_forget.threads_truncated`), чтобы частичная чистка не была тихой. | `memory_forget_service.py:220-250`, `tests/unit/test_memory_forget_scratchpad_fanout.py`, `tests/unit/test_repro_memory_forget_pins.py` |
| 6 | Neo4j `MemoryFact {user_id, entry_key}` | `f.text` заменяется константой `[redacted]`, ставится `expired_at = coalesce(...)` + `redacted_at` + `updated_at`. Стираются **все** версии ключа, включая уже истёкшие: `as_of`-Select отдаёт недавно истёкший узел для более ранних моментов (`expired_at > $as_of`), поэтому фильтр по `expired_at` здесь был бы дырой. История других ключей (`SUPERSEDES`) не затрагивается. Счёт — `palatium_memory_graph_redacted_total{reason="forget"}`. | `domain/graph/write_port.py::REDACTED_FACT_TEXT`, `neo4j_graph_write_port.py::_EXPIRE_CYPHER`, `memory_tool_ops.py:324-329`, `tests/unit/test_repro_neo4j_fact_erasure.py` |
| 7 | `memory.ops` | Ничего не добавляется (forget синхронный, графовый fan-out — в том же вызове). | `memory_tool_ops.py:312-326` |
| 8 | `memory.extract_jobs` | Не трогаются (там только ids, текста нет). | `alembic/versions/g7b8c9d0e1f2...:30-40` |
| 9 | LangGraph checkpoints (ход диалога, который упоминал факт) | **Не стираются**: чекпойнт — состояние хода, а не память. Живёт до `checkpoint`-retention. | `policies/retention.py:284-291` |
| 10 | Redis: pending-карточки `memory:forget:pending:*` | Удаляется запись текущей задачи после успешного MCP-вызова. | `memory_forget_service.py:153,228-230` |
| 11 | Транскрипт сессии (`chat_sessions`/messages) | **Не стираются**: факт мог быть извлечён из реплики, реплика остаётся до `session_transcript`-retention. | `policies/retention.py:73-76`, `jobs/retention.py:143` |
| 12 | Вложения и их индекс (`attachment_attach`, `attachment_index`, embeddings) | **Не стираются** по forget. | `jobs/retention.py:144-156` |
| 13 | Langfuse / трейсы (`observability_llm`) | **Не стираются** по forget (native TTL провайдера). | `policies/retention.py:329-336` |
| 14 | Аудит (`audit_events`) | Пишется **новое** событие о факте забывания (без текста). Старые события не меняются. | `memory_clear_service.py:128-134`, `memory_forget_service.py:157-163` |
| 15 | Бэкапы Postgres / Neo4j, WAL | **Не переписываются** никогда автоматически. | `policies/retention.py:310-315` (`report_only`) |

Вывод по forget: стирается строка `memory.entries` по ключу, пины треда запроса и — для
`user`/`org` — пины всех тредов владельца по записям `sessions` (аудит-пункт b закрыт), и
**текст факта в Neo4j заменяется** константой `[redacted]` (узел остаётся недействительным,
`expired_at`+`redacted_at`). Текст остаётся в: чекпойнте хода, транскрипте, вложениях,
трейсах, бэкапах.

## 2. `clear` — «очистить всю память»

| # | Хранилище / запись | Что происходит при `clear` | Доказательство |
|---|---|---|---|
| 1 | `memory.entries`, **все** `user/<uid>` | Удаляется (`namespaces=None` → без фильтра namespace, но **с** `user_id == uid`). | `memory_clear_service.py:121`, `postgres_memory_port.py:514-535` |
| 2 | `memory.entries`, `chat/thread/<tid>` (факты тредов и scratchpad) | **Удаляются** — но по записи `sessions`, а не по префиксу: `_clear_owned_threads` берёт треды пользователя и для каждого стирает `chat/thread/<tid>` под владельцем `thread:<tid>`. Границы: одна страница `MAX_CLEAR_THREADS=5000` (при достижении `threads_truncated=true` + метрика + фраза называет лимит), а `thread:`-строка **без** строки в `sessions` не угадывается — её забирает retention по `expires_at`. | `memory_clear_service.py:136,192-226`, `domain/memory/clear_payload.py:14`, `tests/unit/test_repro_memory_clear_scope.py` (зелёный контракт), `tests/unit/test_memory_clear_scope.py:180` |
| 3 | `memory.entries`, `org/<oid>` | **Не удаляются**: `user_id = org:<oid>`. | там же |
| 4 | Neo4j `MemoryFact` пользователя | Ставится в очередь op `clear_user_graph`; worker проходит активные факты страницами и для каждого зовёт `expire_fact`, который **заменяет `f.text`** константой `[redacted]` и ставит `expired_at=coalesce(...)`+`redacted_at`. Версии ключа стираются все (фильтра по `expired_at` нет), история других ключей не затрагивается. Счёт — `palatium_memory_graph_redacted_total{reason="clear"}` (одна инкрементация на страницу, по числу стёртых фактов). | `memory_clear_service.py:122-127`, `memory_op_worker.py:130-158`, `neo4j_graph_write_port.py::_EXPIRE_CYPHER`, `tests/unit/test_graph_fact_text_erasure_parity.py` |
| 5 | `memory.ops` | Добавляется строка `clear_user_graph` (durable, lease/fencing). | `memory_op_worker.py` |
| 6 | Redis: pending-карточка clear | Удаляется после успешного прохода. | `memory_clear_service.py:157-175` |
| 7 | Проверенные/пиннутые факты (`verified`, `pinned`) в `user/<uid>` | **Удаляются вместе со всеми** — отдельного «не удалять verified» нет. | `postgres_memory_port.py:514-535` |
| 8 | Чекпойнты, транскрипты, вложения, трейсы, аудит, бэкапы | **Не стираются** (то же, что forget, п. 9–15). | `jobs/retention.py:143-156` |

Вывод по clear: стирается user-namespace Medium, thread-тир (по `sessions`) и асинхронно
«гасится» Graph. `org/<oid>` остаётся **намеренно**: это не личные данные, и «очистить всё»
не должно стирать знания, которые читают другие сотрудники (решение владельца, вариант (a)).
Строка без строки в `sessions` остаётся retention'у — владелец из префикса не выводится.

## 3. Retention-проход (не forget/clear, а плановое)

| Класс | Действие | Окно (default) | Исполняется сейчас? |
|---|---|---|---|
| `session_transcript` | delete | `session_days=30` | да (`jobs/retention.py:143`) |
| `memory_medium` | delete по `expires_at` | зависит от класса факта | да (`MemoryRetentionHandler`) |
| `memory_episode` | delete | `memory_episode_days=365` | да |
| `memory_pii` | anonymize → delete после grace | `memory_pii_days=90` | да |
| `attachment_attach` / `attachment_index` / `attachment_pii` | delete / delete / anonymize | `attachment_pii_days=90` | да |
| `knowledge_orphan` | delete | `knowledge_orphan_days=7` | да |
| `checkpointer` | delete по неактивности | `min(session_ttl, checkpoint_days=30)` | да |
| `mcp_tool_call` | archive → purge | `mcp_archive_days=90`, `mcp_purge_years=3` | да |
| **`neo4j_memory_fact`** | **anonymize** (политика) | `graph_pii_days=90` | **да** — `Neo4jFactRetentionHandler` (`infrastructure/retention/neo4j_fact_handler.py`): PII-факты (`contains_pii=true`) старше окна → `f.text='[redacted]'` + `expired_at=now`, затем `DETACH DELETE` после `anonymize_grace_days`. Без графа (`in_memory`) класс остаётся в отчёте как `not_measured:graph_backend=in_memory`, а не молчаливым нулём. Тесты: `tests/unit/test_retention_neo4j_handler.py` |
| `redis_ephemeral`, `observability_ops/llm` | report_only | native TTL | n/a |
| `audit_chain`, `backup_snapshots`, `processor_external` | report_only | ops-ротация | n/a |

## 4. Что можно и нельзя писать пользователю

**Можно (правда сегодня):**

- «Запись о <факт> удалена из памяти ассистента; заметки об этом факте в текущем диалоге
  сняты».
- «Очистка удаляет личные записи памяти и заметки тредов этого пользователя; общие записи
  организации и история диалогов/вложения остаются» (P1-1: thread-тир стирается по `sessions`).
- «Графовая запись обезличивается: текст факта заменяется маркером, версии и связи остаются
  как надгробие; копии в служебных снимках (журналы, резервные копии) живут до истечения срока
  хранения» (§2.1, `_EXPIRE_CYPHER`).

**Нельзя (было бы ложью):**

- «Удалено отовсюду / безвозвратно / из всех систем».
- «Удалено из истории диалогов, вложений и логов».
- «Ваши данные стёрты из резервных копий».
- «Очистка удаляет всю вашу память» — без оговорки про thread/org.
- «Забыли во всех тредах» — снимается только текущий тред.

## 5. Открытые вопросы (блокируют расширение обещаний)

1. `clear` для `org:<oid>` — нужен столбец автора (`author_user_id`) + ADR + миграция;
   без него нельзя отличить «мою» строку от чужой в общем namespace. Thread-тир этим уже не
   блокируется: он стирается по `sessions` (P1-1 вариант (a)), а вариант (b) — колонка
   владельца — открывается **только** по данным двух метрик (`MASTER_PLAN.md` §3.1.3).
2. Пины во всех тредах — **закрыто**: порт «треды пользователя» уже есть
   (`SessionStore.list_thread_ids`, `sessions.user_id`, `infrastructure/database/models/session.py:28,37`);
   `MemoryForgetService._threads_to_purge` перечисляет их для `user`/`org`. Открытым остаётся
   только лимит страницы: пад треда за `MAX_CLEAR_THREADS` не называется и логируется как
   `memory_forget.threads_truncated` — его забирает retention, как и у clear.
3. Neo4j: redact вместо `expired_at`-only — **закрыто** (дизайн §2.1). Открытым остаётся
   вопрос производительности массового `clear`: сейчас это N адресных `expire_fact` на
   страницу, а не один батчевый `redact_user_facts`; добавлять метод порта — отдельный PR
   с ADR (дизайн §2.1 сам это оговаривает).

## 6. Как перепроверить таблицу

- `rg -n "clear_namespace|expire_fact|forget_matching" src/palatium_ai`
- `uv run pytest tests/unit/test_repro_memory_clear_scope.py tests/unit/test_repro_memory_forget_pins.py tests/unit/test_repro_neo4j_fact_erasure.py -q -rs`
  — `test_repro_memory_clear_scope.py` перестал быть repro: P1-1 закрыл thread-тир, поэтому файл
  стал **зелёным контрактом** (тред и scratchpad стираются, `org:` остаётся намеренно) и пиннит
  решение, а не дефект. В `test_repro_neo4j_fact_erasure.py` регистрация handler'а тоже стала
  зелёным гейтом (`Neo4jFactRetentionHandler`), и стирание `f.text` на `forget`/`clear` (§2.1)
  закрыто тем же файлом — `xfail` в нём больше нет.
  `test_repro_memory_forget_pins.py` тоже снят с `xfail`: fan-out на треды владельца реализован,
  файл пиннит аудит-сценарий (два треда); границы — `tests/unit/test_memory_forget_scratchpad_fanout.py`
  (thread-скоуп не трогает соседей, отказ пада/перечисления, лимит).
- `rg -n "_admitted_slots" src/palatium_ai` + `uv run pytest tests/unit/test_scratchpad_ingress.py -q`
  — ingest-гейт пада (секрет ⇒ слот не сохранён, PII ⇒ слот не кешируется, `load` не отдаёт
  лежачий отказ). Это не стирание, а соседнее обещание: «в кеш попадает только то, что можно
  процитировать обратно» (`MASTER_PLAN.md` §3.1.3 п.10).
