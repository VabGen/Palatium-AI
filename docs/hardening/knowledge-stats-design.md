# `GET /api/knowledge/stats` — дизайн (RLS, без перебора чужих областей)

Статус: **дизайн, не реализовано**. Отдельный PR, отдельно от `drop_memory_items`.
Ничего не коммитить до ответа владельца.

## 1. Зачем

Нужен счётчик «сколько у меня загружено» для панели файлов проекта: владелец видит
свои документы/фрагменты в базе знаний и понимает, почему поиск по файлам пуст
(`GROUNDING_REQUIRED_EMPTY_CORPUS` — штатный исход, см. п. 4 приёмки в
`docs/slo.md`). Эндпоинт **не** отдаёт глобальную статистику и не принимает
идентификатор области параметром.

## 2. Контракт

```
GET /api/knowledge/stats          (authenticated, текущий пользователь сессии)
200 {
  "documents": 12,
  "chunks": 348,
  "threads": 3,
  "updated_at": "2026-11-26T12:00:00Z" | null
}
```

* `user_id` — **только из аутентификации** (`request.state.user_id` / зависимость
  `current_user`). В query/body его нет: иначе эндпоинт стал бы oracle-ом для
  перебора чужих областей.
* `threads` — `count(DISTINCT thread_id)` по своим документам; опционально, если
  окажется, что UI его не использует — убрать из контракта до реализации.
* Никаких `project_id`/`document_id`/`source_document_id` в ответе. Идентификаторы
  области не раскрываются даже свои: ответ — числа, не перечисление.
* Пустая база — `200 {"documents": 0, "chunks": 0, "threads": 0, "updated_at": null}`,
  а не 404: «нет знаний» — валидное состояние.

## 3. SQL и RLS

Один запрос под уже существующим binder-ом
`infrastructure/database/rls.py::set_rls_user_scope`
(`SELECT set_config('palatium.user_id', :uid, true)` — `is_local=true`, живёт до
конца транзакции):

```sql
-- session-транзакция, после set_config('palatium.user_id', :uid, true)
SELECT
    count(*)                         AS documents,
    coalesce(sum(chunk_count), 0)    AS chunks,
    count(DISTINCT thread_id)        AS threads,
    max(updated_at)                  AS updated_at
FROM knowledge.documents;
```

Почему так, а не `count(*) FROM knowledge.chunks`:

1. **RLS — единственный предикат владения.** В запросе нет `WHERE user_id = :uid`,
   поэтому нечего «забыть» и нечего подставить извне. Политика
   `knowledge_documents_user_isolation`
   (`alembic/versions/a2b3c4d5e6f7_add_knowledge_chunks_schema.py:110-118`) уже
   сравнивает `user_id` с `current_setting('palatium.user_id', true)`;
   `ENABLE` + `FORCE ROW LEVEL SECURITY` навешаны на обе таблицы, а рабочая роль
   `palatium_app` — `NOSUPERUSER NOBYPASSRLS` (`b3c4d5e6f7a8_create_palatium_app_role_rls.py`).
   `FORCE` важен: даже владелец таблицы не обходит политику.
2. **Счётчик фрагментов уже денормализован и транзакционен.**
   `PostgresKnowledgePort.ingest_document` пишет `chunk_count=len(command.chunks)`
   в той же транзакции, что и сами chunks; повторный ingest удаляет документ
   (`ON DELETE CASCADE` уносит chunks) и создаёт новый. Поэтому
   `sum(chunk_count)` по своим документам равен числу своих chunks без чтения
   таблицы chunks.
3. **План — index-only scan.** `ix_knowledge_documents_user_thread` имеет
   ведущую колонку `user_id`, поэтому агрегат по своим строкам не сканирует
   таблицу chunks (у неё нет индекса по `user_id`) и не читает чужие строки
   даже под RLS.
4. **`current_setting(..., true)` = NULL при отсутствии настройки** → предикат
   ложен → `0` строк, а не чужая выдача. Это fail-closed на уровне БД, но роутер
   всё равно обязан вызвать `set_rls_user_scope` (пустой `user_id` → `ValueError`,
   то есть 401/500, а не «ноль» как маскировка ошибки аутентификации).

Замечание по дрейфу: если появится путь записи в `knowledge.*` мимо
`ingest_document`, `sum(chunk_count)` разойдётся с `count(chunks)`. Поэтому
контракт порта нужно запинить тестом на одноразовой БД (п. 5), а не полагаться на
«так и было задумано».

## 4. Слои

* `domain/knowledge/stats.py` — `KnowledgeStats` (pydantic, `frozen`): четыре поля.
  Ноль I/O.
* `application/services/knowledge_stats_service.py` — собирает `KnowledgeStats`
  через порт; никакого SQL в сервисе.
* `domain/ports/knowledge_stats.py` (или метод `stats()` в существующем
  `KnowledgePort`) — `async def stats(*, user_id: str) -> KnowledgeStats`.
* `infrastructure/knowledge/postgres_knowledge_port.py` — реализация: одна
  сессия, `set_rls_user_scope`, один SELECT, `KnowledgeStats` из строки.
* `presentation/api/routers/knowledge.py` — `GET /api/knowledge/stats`,
  зависимость текущего пользователя, `response_model=KnowledgeStatsResponse`.
  Прямого доступа к сессии из роутера нет (канон `presentation`).
* Регистрация роутера — там же, где остальные (`presentation/api/...`), отдельным
  коммитом.

## 5. Тесты приёмки

Integration (маркер `integration`, одноразовый pgvector, роль `palatium_app`):

1. `test_stats_counts_only_own_documents_and_chunks` — два пользователя,
   у каждого свой ingest; `stats(user_1)` = счётчики user_1, `stats(user_2)` =
   счётчики user_2; ни одно число не совпадает с суммой.
2. `test_stats_is_zero_for_an_empty_owner` — третий пользователь без документов
   получает нули (не 404, не чужие числа).
3. `test_stats_without_rls_binding_sees_zero_rows` — прямой SELECT без
   `set_rls_user_scope` возвращает `0`, а не строки любого владельца
   (fail-closed; проверяет, что `FORCE` + `NOBYPASSRLS` реально работают).
4. `test_sum_chunk_count_matches_count_chunks_for_owner` — дрейф-гейт:
   `sum(chunk_count)` == `count(*) FROM knowledge.chunks` для своего владельца;
   если порт когда-нибудь начнёт писать chunks иначе — тест красный.
5. Unit: `test_stats_response_has_no_scope_identifiers` — в
   `KnowledgeStatsResponse.model_fields` нет `user_id`/`thread_id`/`project_id`/
   `document_id`; сериализованный ответ — только числа/дата.

## 6. Вне области этого дизайна

* Глобальные/админские счётчики по всем тенантам — только `routers/admin.py`,
  отдельное решение владельца, без выдачи идентификаторов.
* Пагинация списка документов — отдельный эндпоинт: он **обязан** возвращать
  только свои строки через RLS и не принимать `user_id` параметром.
* Индексы: `ix_knowledge_documents_user_thread` уже покрывает агрегат. Новых
  индексов не требуется; если `sum(chunk_count)` окажется неверным на живых
  данных — сначала фикс дрейфа, потом индекс `chunks(user_id)`.
