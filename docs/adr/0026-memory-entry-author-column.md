# 0026. Автор записи памяти: `memory.entries.author_user_id` и DELETE-политика для clear

- **Статус:** proposed (черновик, 2026-11-29). Код и миграция **не** входят в эту запись. Решения владельца по четырём открытым вопросам приняты 2026-11-29 (см. «Вопросы владельцу»); `proposed` сохраняется до выполнения условия перехода — ADR описывает схему, которой в базе ещё нет.
- **Дата:** 2026-11-29
- **Правило-владелец:** 060 (слои памяти, RLS), 020 (fail-closed, границы доверия), 022 (провенанс назначает сервер), 000 (архитектура/RLS), 050 (один источник)
- **Связано:** `docs/hardening/MASTER_PLAN.md` §3.1.3 п.2 (вариант (b) и условие перехода), `docs/hardening/2026-11-27-memory-hardening-design.md` §0, миграции `f1a2b3c4d5e6` (таблица), `b3c4d5e6f7a8` (fail-closed политика)

## Контекст

### 1. `user_id` — это владелец namespace, а не автор

`memory.entries.user_id` хранит владельца бакета:

| namespace | `user_id` в строке |
|---|---|
| `user/<id>` | `<id>` |
| `chat/thread/<tid>` | `thread:<tid>` (`domain/memory/namespaces.py:13-21`) |
| `org/<oid>` | `org:<oid>` |

Автора в строке нет. Из этого два факта, оба видимые в коде:

* `clear_namespace(user_id=<id>, namespaces=None)` — один `DELETE ... WHERE user_id = <id>`
  (`infrastructure/memory/postgres_memory_port.py:514-535`) — физически не может удалить
  thread/org-строки: у них другой owner.
* Отличить «строку, которую сказал человек» от «строку другого участника того же треда»
  нечем: у обеих rows owner `thread:<tid>`.

### 2. Что сделано вместо этого (вариант (a)) и чем он платит

Действующая реализация clear берёт **список тредов пользователя** из `sessions`
(`application/services/memory_clear_service.py:192-224`) и чистит каждый thread-namespace
под его owner `thread:<tid>`. Это корректно по RLS (каждый вызов видит только свой бакет),
но:

* лимит `MAX_CLEAR_THREADS = 5000` (`domain/memory/clear_payload.py:14`) превращает
  «стереть всё моё» в «стереть первую страницу», и на границе 5000 сервис вынужден
  сообщать **сильную** претензию `threads_truncated=true`, хотя не знает, есть ли 5001-й;
* бакет без строки в `sessions` (residual `thread:<id>`) не удаляется вовсе — остаётся
  метрика `palatium_memory_residual_thread_rows` и retention по `expires_at`;
* `org/`-строки не удаляются (продуктовое решение), и это правильно, но причина —
  в сервисе, не в БД: любой новый код, зовущий `clear_namespace` иначе, может их задеть.

`MASTER_PLAN` §3.1.3 п.2 уже зафиксировал **условие перехода** к варианту (b), и оно
измеримое: (i) `palatium_memory_residual_thread_rows` устойчиво > 0 на рабочем контуре,
**или** (ii) у реальных пользователей встречается `threads_truncated=true`. Пока оба
нулевые — вариант (a) достаточен, и эта ADR остаётся `proposed`.

### 3. Почему нельзя «просто расширить RLS на чтение»

Очевидная идея — сделать политику `USING (user_id = scope OR author_user_id = scope)`, —
неверна: она дала бы автору **чтение** всех его строк в общих бакетах из чужого
thread-scope. Это расширение видимости, а clear — операция удаления. Политика должна
расширять только `DELETE`.

## Решение

### 1. Колонка (nullable) и её источник

```sql
ALTER TABLE memory.entries ADD COLUMN author_user_id varchar(128) NULL;
```

* **Nullable навсегда.** `NULL` — честное «автор неизвестен» (старые строки, `org/`,
  residual-бакеты). Никакого дефолта, никакого `NOT NULL DEFAULT user_id`: дефолт
  превратил бы «неизвестно» в «владелец» и вернул бы нас к текущему дефекту.
* **Значение назначает сервер, не клиент.** Источник — параметр `put(...,
  author_user_id: str | None)`, который заполняет актор хода (`MemorySaveService`,
  `SessionScratchpadService`, extract worker), а не `value["user_id"]` из JSONB. Это
  прямое следствие ADR-0022: провенанс назначает сервер; JSONB — пользовательский ввод.
  Гейт: контрактный тест, что `put` не читает автора из `value` (мутация обязательна:
  заменить параметр на `value.get("user_id")` → тест краснеет).
* **Инвариант формы** — `CHECK` на **явном признаке области**, а не на префиксе через
  `LIKE`. Область (`user` / `thread` / `org`) уже существует как первоклассное понятие в
  домене: `MemoryNamespacePolicy._VALID_KINDS` (`domain/policies/memory_namespace.py:31`) и
  `namespace_kind` в контракте `request_save`. В SQL же она до сих пор была размазана по
  `LIKE 'чат/тред/%'`-сравнениям, и это ровно тот случай, когда «строка, похожая на
  namespace» выдаётся за типизированное значение. Вводится один предикат-функция:

  ```sql
  CREATE FUNCTION memory.namespace_area(ns text) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
      SELECT CASE
          WHEN ns LIKE 'user/%'        THEN 'user'
          WHEN ns LIKE 'chat/thread/%' THEN 'thread'
          WHEN ns LIKE 'org/%'         THEN 'org'
          ELSE 'unknown'
      END
  $$;
  ```

  и `CHECK` использует только её результат:

  ```sql
  ALTER TABLE memory.entries ADD CONSTRAINT memory_entries_author_shape CHECK (
      author_user_id IS NULL
      OR memory.namespace_area(namespace) = 'user'      -- автор = владелец
      OR memory.namespace_area(namespace) = 'thread'    -- автор ≠ owner thread:<tid>
  ) NOT VALID;
  ```

  Почему так, а не `LIKE` прямо в ограничении:

  1. **`LIKE` в `CHECK` отказывает «в открытую».** Опечатка (`'chat/tread/%'`) не ломает
     загрузку — она просто никогда не совпадает, и `CHECK` молча разрешает всё. Ограничение,
     которое не может сработать, хуже отсутствующего: оно выглядит защитой. Функция с
     закрытым словарём возвращает `'unknown'`, и `CHECK` **отвергает** такую строку с
     непустым автором (fail-closed), а не пропускает.
  2. **Одна реализация вместо четырёх.** Сейчас понятие «область» повторяется в `CHECK`,
     в DELETE-политике, в сервисе и в тестах. Любая правка в одном месте расходится с
     остальными, и расхождение не видно: политика исключает `org/`, а `CHECK` про `org/`
     просто молчит. Функция — единственный источник, политика и ограничение спрашивают его
     же (`memory.namespace_area(namespace) <> 'org'` вместо `NOT LIKE 'org/%'`).
  3. **`LIKE` — шаблон, а не тип.** `_` и `%` в *шаблоне* значат больше, чем видит читатель,
     и новая область (`chat/threads-public/…`) не отличима от старой на глаз. Словарь
     `{user, thread, org, unknown}` — это перечисление, которое можно проверить тестом
     (в т.ч. паритет с Python-версией), а не регулярку, которую надо перечитывать.
  4. **Дешевле, чем колонка.** Материализованный `STORED GENERATED` столбец области
     потребовал бы полного переписывания таблицы под `ACCESS EXCLUSIVE` (см. §«Оценка
     стоимости DDL»), а `CHECK` с `IMMUTABLE`-функцией — только один `VALIDATE`-проход.
     Если фильтр когда-нибудь станет горячим, столбец добавляется отдельной миграцией из
     **той же** функции — семантика не меняется, меняется только стоимость.

  `org/`-строка с непустым автором становится невозможной на уровне БД, а не соглашения;
  новая область обязана быть добавлена в функцию (одна правка + тест паритета), иначе её
  строки с автором отвергаются — то есть новая область не может «просочиться» без ревью.
* **Индекс** — частичный, только для DELETE по автору:
  ```sql
  CREATE INDEX ix_memory_entries_author ON memory.entries (author_user_id)
  WHERE author_user_id IS NOT NULL;
  ```
  Он не нужен ни одному SELECT-пути (чтение остаётся owner-scoped), поэтому и partial.

### 2. Автор приходит только от аутентифицированного актора

`author_user_id` — провенанс, а провенанс в этом репозитории назначает сервер
(ADR-0022), поэтому вопрос не «валидируем ли мы вход», а «есть ли в пути `put` точка, где
клиентский ввод физически не может стать автором». Она есть, и это не новое звено, а
существующая цепочка:

| шаг | факт в коде |
|---|---|
| 1. JWT → `AuthPrincipal` | `presentation/security/jwt.py:67-82` — `subject` берётся из проверенных `claims["sub"]`; невалидный токен не даёт принципала |
| 2. принципал в запросе | `presentation/security/deps.py:12-21` — `get_principal` отдаёт `request.state.principal`, иначе 401 |
| 3. подпись владельца | `presentation/api/routers/memory.py:80,96` — `owner_user_id=principal.subject`; из тела запроса владелец не читается |
| 4. сверка области | `domain/policies/memory_namespace.py:68-72` — `user`-область требует `scope_id == owner`, иначе `ValueError("scope_id must match authenticated user")` |
| 5. актор в вызове | `application/services/memory_save_service.py:169-190` — `call_mcp_tool(..., actor_user_id=payload.user_id)` |
| 6. перезапись аргументов | `domain/policies/memory_namespace.py:159-161` — `args["user_id"] = user_actor`: значение из аргументов **перезаписывается** актором, а не сверяется с ним |
| 7. запись | `infrastructure/mcp/memory_tool_ops.py:195,256` — `_validate_save_identity(arguments)` → `put(namespace, entry_key, stored)` |

Отсюда правило для реализации: `put` получает `author_user_id` из **того же** значения,
что уже прошло шаги 5–6 (`payload.user_id` / `identity.user_id`), и никогда из `value`.
Это ровно та же форма, что уже принята для владельца: `resolve_user_id`
(`infrastructure/memory/user_scope.py:29-46`) явно игнорирует `value["user_id"]`, когда
namespace сам называет владельца, и документирует, что payload — не граница доверия.
Новый параметр не должен заводить вторую, «свою» логику извлечения актора.

Три места вызова `put`, и все три обязаны передать автора явно:
`infrastructure/mcp/memory_tool_ops.py:256` (save_memory), `:621` (memory_verify),
`application/services/session_scratchpad.py:111` (scratchpad). Для extract-worker автора
называет не текст, а владелец треда из `sessions` — тем же правилом, что и backfill.

Гейты:

* unit: `put` не читает автора из `value` — мутация «заменить параметр на
  `value.get("user_id")`» краснит тест;
* unit: `bind_mcp_memory_arguments` перезаписывает подставленный `user_id` актором
  (переиспользуется существующий кейс политики, не новый тест «на всякий случай»);
* integration под `palatium_app` (ниже, кейс 7): строка, записанная A с подставленным
  `author_user_id=B`, получает автора **A**, и scope A не может удалить строки B.

### 3. Backfill — только по однозначному владельцу

Три случая, и только два из них однозначны:

| namespace | источник истины | backfill |
|---|---|---|
| `user/<uid>` | owner — сам человек | `author_user_id = user_id` |
| `chat/thread/<tid>` | `palatium_ai.sessions`: `UNIQUE(thread_id)`, `sessions.user_id` | `author_user_id = s.user_id`, **если** строка сессии есть и `s.user_id IS NOT NULL` |
| `org/<oid>` | автора нет (много писателей) | **не заполняется** (`NULL`) |
| residual `chat/thread/<tid>` без строки сессии | владелец неизвестен | **не заполняется** (`NULL`), не угадывается |

```sql
UPDATE memory.entries e
SET author_user_id = e.user_id
WHERE e.author_user_id IS NULL
  AND memory.namespace_area(e.namespace) = 'user';

UPDATE memory.entries e
SET author_user_id = s.user_id
FROM palatium_ai.sessions s
WHERE e.author_user_id IS NULL
  AND memory.namespace_area(e.namespace) = 'thread'
  AND e.namespace = 'chat/thread/' || s.thread_id
  AND s.user_id IS NOT NULL;
```

Замечания, которые важны при реализации:

* `sessions.user_id` **nullable** (`UserTrackingMixin`, `infrastructure/database/base.py:64`),
  поэтому `IS NOT NULL` обязателен: NULL-владелец — это «неизвестно», а не «все».
* `thread_id` уникален (`models/session.py:32`), значит тред не имеет двух владельцев и
  backfill не выбирает между ними.
* Скрипт идемпотентен (`WHERE author_user_id IS NULL`) и переиспользуем на горячем
  контуре после переноса владения тредом: автор — это «кто написал», а не «кто владеет
  сейчас», поэтому повторный прогон по старым строкам не переписывает историю.
* Порядок в одной миграции: `CREATE FUNCTION memory.namespace_area` → `ADD COLUMN`
  (nullable, без rewrite) → `CHECK ... NOT VALID` → два `UPDATE` (батчами) →
  `VALIDATE CONSTRAINT` → `CREATE INDEX ... WHERE` (`CONCURRENTLY` вне транзакции, если
  объём того требует — см. «Оценка стоимости DDL»). `CHECK` создаётся `NOT VALID` и
  валидируется **после** backfill: иначе он проверял бы те самые строки, которые backfill
  собирается исправить, и падал бы на исторических данных. На больших объёмах `UPDATE` —
  батчами (`ctid`/`id`-окно), иначе одна транзакция держит блокировку строк и WAL-пик.
  Точный размер батча — по `RETENTION_BATCH_SIZE` (существующий ключ), новых env-ключей нет.
* `downgrade`: `DROP POLICY`, `DROP INDEX`, `DROP CONSTRAINT`, `DROP COLUMN`,
  `DROP FUNCTION memory.namespace_area` — в обратном порядке (см. «Откат»).
  Данные колонки теряются: это осознанно, downgrade — аварийный путь.

### 4. Политика для `org/`-строк

Решение владельца (зафиксировано в `MASTER_PLAN` §3.1.3 п.2): общие `org/`-строки **не**
являются личной памятью и clear их **не** удаляет. ADR закрепляет это на двух уровнях:

1. `author_user_id` для `org/` никогда не заполняется (backfill выше + `CHECK` выше);
2. предикат DELETE явно исключает область (`memory.namespace_area(namespace) <> 'org'`), а
   не совпадение с префиксом, чтобы правило не зависело от аккуратности будущего кода.

### 5. RLS-предикат для clear

Чтение не меняется. Текущая fail-closed политика
(`b3c4d5e6f7a8_create_palatium_app_role_rls.py:22,45-51`) остаётся как есть:

```
nullif(current_setting('palatium.user_id', true), '') IS NOT NULL
AND user_id = current_setting('palatium.user_id', true)
```

Добавляется **отдельная** политика только для DELETE (permissive-политики для одной
команды объединяются по OR, поэтому прежняя семантика «владелец может удалять своё»
сохраняется):

```sql
CREATE POLICY memory_entries_clear_authored ON memory.entries
FOR DELETE
USING (
    nullif(current_setting('palatium.user_id', true), '') IS NOT NULL
    AND memory.namespace_area(namespace) <> 'org'
    AND (user_id = current_setting('palatium.user_id', true)
         OR author_user_id = current_setting('palatium.user_id', true))
);
```

Что это даёт без единой правки сервиса: `clear_namespace(user_id=<id>, namespaces=None)`
под scope `<id>` начинает удалять и `chat/thread/<tid>`-строки, где автор — этот человек,
включая scratchpad (он лежит в том же треде). Значит `_clear_owned_threads`, лимит
`MAX_CLEAR_THREADS` и флаг `threads_truncated` становятся не нужны — их удаление входит
в тот же PR, что и миграция, с записью в `docs/slo.md` (метрики
`palatium_memory_clear_threads` / `..._thread_cap_total` снимаются или помечаются
устаревшими, а не «тихо исчезают»).

Что это **не** даёт: строки другого участника того же треда остаются (это правильно:
clear — «моя память»), и `org/` остаются всегда.

Один `DELETE` на пользователя должен быть батчевым (`DELETE ... WHERE id IN (SELECT id
... LIMIT :batch)` в цикле) — сейчас `clear_namespace` режет всё одним оператором, что на
авторских строках станет заметно.

**Отвергнутая альтернатива:** SECURITY DEFINER-функция `memory.clear_for_author(uid)`
(паттерн retention-RPC). Отвергнута как более широкая поверхность: привилегированная
функция обходит RLS целиком и требует `GRANT EXECUTE` + собственной проверки, что `uid`
— это принципал HITL-карточки; политика `FOR DELETE` не добавляет ни одного нового
права, только сужает, что именно может быть удалено. К RPC вернёмся, если понадобится
удалять межтредовые строки без сессии.

## Оценка стоимости DDL

Колонка, `CHECK` и индекс — три операции с *разной* ценой, и смешивать их в одну
«миграцию на большой таблице» нельзя: две из них метаданные, две — `O(n)`. Ниже команда
для владельца (read-only до последнего шага) и калибровка, снятая на одноразовом кластере.

### Что снять до миграции (только чтение, прод)

```sql
-- Объём и размер: от них линейно зависят VALIDATE / индекс / backfill.
SELECT count(*)                                   AS rows,
       pg_size_pretty(pg_total_relation_size('memory.entries')) AS total,
       pg_size_pretty(pg_relation_size('memory.entries'))       AS heap,
       pg_size_pretty(pg_relation_size('memory.entries_toast')) AS toast
FROM memory.entries;

-- Сколько строк вообще попадут под backfill (второй UPDATE — с join-ом к sessions).
SELECT count(*) FILTER (WHERE namespace LIKE 'user/%')        AS user_rows,
       count(*) FILTER (WHERE namespace LIKE 'chat/thread/%') AS thread_rows,
       count(*) FILTER (WHERE namespace LIKE 'org/%')         AS org_rows
FROM memory.entries;

-- Нижняя граница стоимости VALIDATE: ровно этот проход, но без DDL.
\timing on
EXPLAIN (ANALYZE, TIMING OFF, BUFFERS OFF)
SELECT count(*) FROM memory.entries WHERE namespace IS NOT NULL;
```

### Замер (одноразовый кластер, 200 000 строк / 12 MB, локальный docker, тёплый кэш)

| шаг | время | что это значит |
|---|---|---|
| `ADD COLUMN ... NULL` | **2.8 ms** | только метаданные, `O(1)` при любом `n`; берётся `ACCESS EXCLUSIVE` на мгновение |
| `ADD CONSTRAINT ... CHECK ... NOT VALID` | **3.1 ms** | метаданные, строки не читаются |
| `VALIDATE CONSTRAINT` (1/3 строк не-NULL) | **86 ms** | один полный проход; `SHARE UPDATE EXCLUSIVE` — чтение/запись идут, DDL ждёт |
| `VALIDATE` (все NULL, сразу после `ADD COLUMN`) | **17 ms** | короткое замыкание по первому предикату |
| `CREATE INDEX CONCURRENTLY` (partial, 1/3 строк) | **122 ms** | не блокирует запись; в 2–3 раза дольше обычного `CREATE INDEX` |
| `UPDATE ... SET author_user_id = user_id` (66 666 строк) | **370 ms** | переписывание строк + WAL; самая дорогая часть, поэтому батчами |

Линейная экстраполяция (её надо подтвердить на реальном объёме, не принимать на веру):
`VALIDATE ≈ 0.4 ms / 1 000 строк`, `partial index ≈ 0.6 ms / 1 000 строк`,
`backfill ≈ 5.5 µs / обновлённую строку`. Для реального диска и трафика умножать на 3–5
(локальный docker с тёплым кэшем — оптимистичная нижняя граница; индекс на миллионах
строк растёт как `n log n`, а не линейно).

### Решение по объёму

| `count(*)` | как делать |
|---|---|
| < 1 млн | одна транзакция миграции: `ADD COLUMN` → `CHECK NOT VALID` → `VALIDATE` → индекс; backfill отдельным шагом |
| 1–10 млн | обязательно `SET lock_timeout = '3s'` (иначе `ACCESS EXCLUSIVE` копит очередь и встаёт API), `CREATE INDEX CONCURRENTLY` вне транзакции, backfill батчами по `RETENTION_BATCH_SIZE` |
| > 10 млн | `ADD COLUMN` и `CHECK NOT VALID` отдельной быстрой миграцией; `VALIDATE` и индекс — отдельными шагами между релизами; backfill — джобом, а не миграцией |

Ключевое: `VALIDATE` **не** переписывает таблицу (в отличие от `STORED GENERATED`
столбца области, см. §1 — там был бы полный rewrite под `ACCESS EXCLUSIVE`), поэтому
именно функция + `CHECK` выбраны вместо материализованной колонки. Батчевый backfill
обязан быть идемпотентным (`WHERE author_user_id IS NULL`) — тогда прерванный прогон
продолжается, а не начинается заново.

## Тестирование на одноразовой БД под ролью `palatium_app`

Ничего из этого раздела не применяется к рабочей базе. Контур — тот же, что у остальных
RLS-гейтов, и он единственный, где агент имеет право на DDL/DML.

**Кластер.** Образ — пин из `docker-compose.yml:179`
(`pgvector/pgvector:pg18@sha256:2ba9ca5f2e7daa0f0e7723cba1ee9167bab54efd3640516a44ac1a928dd67e7a`),
поднятый на `127.0.0.1:55432` с `POSTGRES_DB=palatium_disposable`. Любая мутирующая
команда идёт только за `uv run python scripts/db_target_guard.py && …`
(`scripts/db_target_guard.py:104-120`: host+port **и** суффикс `_disposable`, bypass-флага
нет). Миграции: `alembic upgrade head` читает `settings.db.async_dsn`
(`alembic/env.py:95,133`), поэтому `POSTGRES_HOST/PORT/DB` задаются в процессе, а не в
`env/.env`.

**Роль.** DDL и backfill выполняет суперпользователь кластера. Проверки — от имени
`palatium_app` (`NOSUPERUSER NOBYPASSRLS`, миграция `b3c4d5e6f7a8`): именно так RLS
включается в силу, и именно так тест ловит политику, которая «есть», но ничего не
фильтрует. Готовая обвязка уже работает —
`tests/integration/test_memory_rls_tenant_isolation.py:144-204` создаёт/гарантирует роль,
выдаёт `GRANT` на схему `memory`, проверяет `rolsuper=false, rolbypassrls=false` через
`pg_roles` и подключается отдельным engine под этой ролью. Новый тест автора
расширяет тот же файл, а не поднимает второй стенд.

**Новые кейсы (в том же файле):**

| # | Действие (scope A, роль `palatium_app`) | Ожидание |
|---|---|---|
| 1 | `DELETE` thread-строки `author=A` в треде A | удалена (новая политика `OR author_user_id`) |
| 2 | `DELETE` thread-строки `author=B` в том же треде | **не** удалена (0 строк) |
| 3 | `DELETE` `org/<oid>`-строки | **не** удалена (`memory.namespace_area(...) <> 'org'`) |
| 4 | scope A против `user_id=B` | **не** удалена (старая owner-политика не ослаблена) |
| 5 | `SELECT` под scope `thread:<tid>` | видимость **не** расширена: политика `FOR DELETE` не участвует в чтении |
| 6 | `INSERT`/`UPDATE` с `author_user_id` вне формы `CHECK` | отказ БД (`memory_entries_author_shape`) |
| 7 | **Подставленный автор:** A пишет в свой тред с `author_user_id=B` (аргумент MCP), затем удаляет под своим scope | строка получает `author_user_id=A` (перезапись актором, §2); даже если бы B там оказался — `DELETE` A вернул бы 0 строк |

Кейс 7 — это две проверки в одном тесте, и обе нужны, потому что защищают разные вещи:
запись автора B **не должна произойти** (серверная перезапись аргументов), а если бы она
всё-таки произошла (старый клиент, ручной SQL), политика обязана вести себя безопасно:
чужой автор просто не даёт права на удаление, а не «удаляет по чужому имени». Первая
половина ловится на уровне `bind_mcp_memory_arguments` + `put`, вторая — только под
`palatium_app` (суперпользователь RLS не проверяет, поэтому кейс бессмыслен вне роли).

**Гейт «нет скипов».** Прогон идёт с `PALATIUM_REQUIRE_DB=1`
(`tests/support/database.py:25-41`): пропавший `DATABASE_URL` становится падением, а не
`skip`. Отдельно тест сам отказывается работать на не-одноразовом URL
(`_refuse_a_working_database`, тот же предикат, что у guard'а, импортирован — не
скопирован).

**Миграция.** `upgrade` → три кейса backfill (`user/`, thread с сессией, thread без
сессии) → `downgrade` → повторный `upgrade`, всё на одноразовом кластере. Проверяется
`pg_policies`/`pg_constraint`/`pg_indexes` **до и после** (снимок, а не «команда не
упала»), и что после downgrade таблица доступна на запись старому коду.

## Откат

Порядок обратный созданию; каждая строка идемпотентна (`IF EXISTS`), чтобы откат
проходил и на базе, где миграция упала посередине.

```sql
DROP POLICY IF EXISTS memory_entries_clear_authored ON memory.entries;   -- 1
DROP INDEX IF EXISTS ix_memory_entries_author;                           -- 2
ALTER TABLE memory.entries DROP CONSTRAINT IF EXISTS memory_entries_author_shape;  -- 3
ALTER TABLE memory.entries DROP COLUMN IF EXISTS author_user_id;         -- 4
DROP FUNCTION IF EXISTS memory.namespace_area(text);                     -- 5
```

* **Функция (5) удаляется последней и только если на неё больше ничего не ссылается.**
  Пока живы `CHECK` (3) или политика (1), `DROP FUNCTION` упадёт — это правильный отказ,
  а не помеха: он означает, что порядок отката нарушен. `memory.namespace_area` — общий
  предикат, и её удаление при живом зависимом объекте снесло бы защиту молча.

* **Сначала политика (1), потом колонка (4).** Обратный порядок на мгновение оставил бы
  политику, ссылающуюся на несуществующую колонку: `DELETE` начал бы падать, а не
  «вернуться к прежнему поведению».
* **Колонка (4) удаляется вместе с данными.** Значения автора не
  восстанавливаются: откат — аварийный путь, а не обратимая операция. До удаления
  колонки стоит снять снимок (`COPY (SELECT user_id, namespace, entry_key,
  author_user_id FROM memory.entries WHERE author_user_id IS NOT NULL)`) — это
  единственная копия провенанса, которую БД не восстановит из `sessions`
  (владение тредом могло смениться).
* **Код откатывается первым.** `put(..., author_user_id=...)` — необязательный параметр,
  поэтому старая и новая схема совместимы в обе стороны: деплой кода без записи автора →
  откат миграции → потеря только тех значений, что успели записаться. Обратный порядок
  (схема раньше кода) оставил бы `clear` без новых строк и с прежним лимитом
  `MAX_CLEAR_THREADS` — деградация, а не поломка, но её видно в метрике
  `palatium_memory_clear_thread_cap_total`.
* **`downgrade()` в миграции — ровно эти пять строк** (плюс, при наличии, откат
  backfill-батчей не нужен: данные удаляются вместе с колонкой). Тест `downgrade`
  обязателен в том же PR: правило `meetings.mdc` требует проверять обе стороны.
* **Что НЕ откатывается этим скриптом:** удаление кода `_clear_owned_threads` и полей
  `threads_truncated`. Они возвращаются вместе с релизом сервиса, иначе clear продолжит
  пользоваться новым путём на старой схеме — то есть работать хуже, чем до внедрения.

## Последствия

* **Преимущество:** clear перестаёт быть «страницей из 5000» и residual-бакеты,
  атрибутированные тредом, удаляются штатно; `threads_truncated` уходит из контракта
  ответа (текст подтверждения становится честнее, а не шире).
* **Цена:** одна nullable-колонка и `CHECK` на горячей таблице; backfill зависит от
  `sessions.user_id` — при NULL-владельце строка остаётся `NULL` и живёт до retention.
  Это видимая, измеряемая граница, а не молчаливая потеря.
* **Доверие к автору — прикладное.** БД не может проверить, что `author_user_id` —
  настоящий актор: RLS-scope равен владельцу namespace (`thread:<tid>`), а автор — другое
  лицо, поэтому `WITH CHECK` на равенство scope невозможен по построению. Компенсация:
  явный параметр `put`, запрет читать автора из JSONB (контрактный тест + мутация),
  `CHECK` формы выше. Остаточный риск: сфабрикованный автор приведёт к удалению
  *собственной* строки атакующего при clear жертвы — не чтение и не потеря чужих данных.
* **Graph не входит в это решение.** У `MemoryFact` та же структура (`user_id` = owner,
  `entry_key`), и forget графа сейчас гасит/редактирует факт по `(user_id, entry_key)`,
  то есть по владельцу. Перенос автора в граф — отдельное решение (второй ADR), иначе
  один ADR будет про две модели данных. Пока graph-путь наследует owner-семантику.
* **Что должно быть зелёным вместе с реализацией** (Definition of Done):
  * unit: `put` пишет автора из параметра, `value["user_id"]` игнорируется (с мутацией);
  * unit/contract: `pg_policies` содержит `memory_entries_clear_authored` и она **не**
    расширяет SELECT (снимок политик, как у остальных RLS-гейтов);
  * integration (одноразовая БД, роль `palatium_app`): A-authored thread-строка удаляется
    clear'ом A; B-authored в том же треде — нет; `org/` — нет; scope A не удаляет
    user-строки B (расширение существующего `test_memory_rls_tenant_isolation.py`);
  * migration: `upgrade` → backfill корректен на трёх кейсах (`user/`, thread с сессией,
    thread без сессии), `downgrade` возвращает схему; оба прогоняются на одноразовом
    кластере под `scripts/db_target_guard.py`;
  * golden: текст подтверждения clear не обещает больше, чем удалено (строка в
    `docs/slo.md` при изменении контракта `threads_truncated`).

## Вопросы владельцу (блокируют переход `proposed → accepted`)

**Статус: решения приняты 2026-11-29, ADR остаётся `proposed`.** Ниже — исходный вопрос
и принятое решение рядом. `proposed` сохраняется до выполнения условия перехода из п.1:
ADR описывает схему, которой в базе ещё нет; `accepted` — это «реализовано и проверено»,
а не «согласовано».

### 1. Условие перехода — ПРИНЯТО

Исходный вопрос: кто и на каком окне читает `palatium_memory_residual_thread_rows` /
`threads_truncated`; считается ли единичный residual-ряд на staging триггером; что делать,
если оба нулевые год.

**Решение:**

* **Ежемесячная проверка** обоих значений человеком; метрика доступна и человеку
  (`memory_report` / CLI), и алерту — то есть проверка не зависит от того, кто открыл
  дашборд. Окно — календарный месяц, не «7/30 дней от релиза»: residual-строки не
  появляются мгновенно, и короткое окно мерило бы шум, а не остаток.
* **Закрытие как `rejected`**, если за **3 месяца подряд** оба значения нулевые **при
  подтверждённом чтении метрик** (серия существует и скрейпится; «нет данных» ≠ «ноль»).
* Единичный residual-ряд на staging **не** триггер: staging — не тот контур, где живут
  пользовательские треды.
* Следствие, которое надо назвать вслух: пока условие не выполнено, вариант (b) не
  начинается. Это продуктово-эксплуатационная граница, а не техническая.

### 2. Политика для `org/` — ПРИНЯТО

**Решение:** `author_user_id` для `org/` — **`NULL` навсегда**; удаление вклада сотрудника
из общих данных — **отдельный ADR** (право на стирание в общих данных конфликтует с
правом организации хранить их, и решать это внутри ADR про колонку нельзя).
Строки при увольнении переходят организации, не исчезают. Владелец бакета остаётся
`org:<oid>`, а не человек. `CHECK` и предикат DELETE это закрепляют (см. §4, §5).

### 3. Контракт ответа clear — ПРИНЯТО

**Решение:** `threads_truncated` — **deprecated на один релиз**, затем удалить (вместе с
полем в ответе и текстом в `locales/*.ftl`). То есть `false` в этот релиз значит «поле
больше ничего не означает», и это должно быть сказано в `docs/slo.md` и в самом PR —
иначе поле врёт о причине своего отсутствия.

### 4. Residual-треды — ПРИНЯТО

**Решение:** оставить до `expires_at`, эвристику **не** включать. Строка
`chat/thread/<tid>` без `sessions`-строки остаётся с `author_user_id = NULL` и доживает
до своего срока хранения. «Владелец бакета появился позже» — это домысел о том, кто
писал, а не факт; backfill по нему переписал бы историю.

## Что остаётся открытым (не блокирует реализацию)

1. Паритет SQL-функции `memory.namespace_area` и Python-предиката области: тест нужен, но
   его место — `tests/integration` (функция живёт в БД), а не unit. Решение о форме
   (отдельная таблица кейсов vs property-тест на генераторе namespace-строк) — при
   реализации, не сейчас.
2. Судьба `palatium_memory_clear_threads` / `..._thread_cap_total` при удалении
   `_clear_owned_threads`: снять серию или пометить deprecated — решается в PR, который
   удаляет код (метрики не исчезают «тихо», это правило 040).
3. Батчевый `clear_namespace` (§5) — отдельная правка цикла, не часть миграции; нужен
   свой тест на «прерванный батч не оставляет политику в полу-состоянии» (её и не может:
   `DELETE` идемпотентен).

