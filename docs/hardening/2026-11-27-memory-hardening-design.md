# Дизайн: закрытие пробелов стирания памяти

- **Дата:** 2026-11-27
- **База:** `e984631` (ветка `dev`), рабочее дерево — read-only
- **Статус:** предложение. В этой итерации **не меняется продуктовый код и не добавляются
  env-ключи**; созданы только тесты-спеки (`xfail(strict=True)`) и этот документ.
- **Связано:** `docs/hardening/2026-11-27-memory-erasure-matrix.md` (что стирается сейчас).

Исполнимые спеки, которые краснеют на текущем коде и станут XPASS после фикса:

| Пункт | Файл спеки |
|---|---|
| §1 отказ старта | `tests/unit/test_memory_startup_erasure_gate.py` |
| §2 Neo4j текст | `tests/unit/test_repro_neo4j_fact_erasure.py` |
| §3 embed при `put` | спеки нет: нужен реальный `PostgresMemoryPort` (см. тест-план) |
| §4 MemorySaver | спеки нет: нужен monkeypatch импорта савера (см. тест-план) |
| §5 стирание clear/forget | `tests/unit/test_repro_memory_clear_scope.py` (зелёный контракт после P1-1), `test_repro_memory_forget_pins.py` (`xfail`) |

---

## 0. Сквозной блокер: `owner` — это не автор

`memory.entries.user_id` хранит **владельца namespace**, а не автора записи:

- `user/<id>` → `<id>`;
- `org/<id>` → `org:<id>`;
- `chat/thread/<id>` → `thread:<id>`.

`resolve_user_id` (`infrastructure/memory/user_scope.py:22-49`) намеренно игнорирует
`value["user_id"]` для этих namespace — это правильно для изоляции, но означает, что:

1. `clear_namespace(user_id=<id>, namespaces=None)` физически не может удалить
   thread/org-строки пользователя: у них другой owner (`postgres_memory_port.py:520-535`).
2. Даже если добавить `namespaces=[thread, org]`, удаление заденет **других**
   участников треда/организации: автора в строке нет.

**Следствие для дизайна:** «стереть всё, что пользователь сказал» требует отдельного
столбца автора (например, `author_user_id` в `memory.entries` + backfill + RLS-предикат,
который для `clear` матчит `owner = user OR author = user`). Это изменение схемы и ADR,
а не правка сервиса. Пока столбца нет, честный контракт `clear` — «только мои
user-namespace записи», и именно так должен звучать пользовательский текст (см. матрицу,
§2).

Тот же блокер был у scratchpad: пин лежит под `chat/thread/<tid>`, поэтому «снять пины во всех
тредах» требует перечисления тредов пользователя (`sessions.user_id` существует —
`infrastructure/database/models/session.py:28,37`), а не одного `payload.thread_id`.
**Реализовано 2026-11-27:** `MemoryForgetService._threads_to_purge` перечисляет треды владельца
(`SessionService.list_thread_ids`, лимит `MAX_CLEAR_THREADS`) для `user`/`org`; `thread`-скоуп
остаётся локальным намеренно (чужая заметка в другом разговоре не была целью forget).
Отказ перечисления деградирует к треду запроса и логируется, упор в лимит — тоже
(`memory_forget.threads_truncated`); границы — `tests/unit/test_memory_forget_scratchpad_fanout.py`.

---

## 1. Отказ старта в staging/production

### Проблема

- `MEMORY_BACKEND=mem0` → `forget()` возвращает `False`, `clear_namespace()` — `0`
  (`mem0_adapter.py:235-248`); `graphiti` — то же (`graphiti_adapter.py:211-224`).
  HITL-карточка approve проходит, стирания нет.
- `MEMORY_CROSS_ENCODER_RERANK=true` подключает `TokenOverlapCrossEncoder` — лексический
  стаб (`bootstrap.py:241-245`, `stub_cross_encoder.py:9-21`), а не cross-encoder.
- `/ready` уже предупреждает про `MEMORY_BACKEND != postgres`
  (`presentation/api/routers/health.py:42-45`), но это `status=degraded` + HTTP 200:
  процесс продолжает обслуживать «удаляющие» карточки.

### Решение

Модуль: `src/palatium_ai/core/config/settings.py` — кросс-конфигурационный
`model_validator(mode="after")` у `Settings`. Это единственное место, которое видит и
`app.environment`, и `memory.backend`, не нарушая «core не импортирует domain» (000).

```python
_ERASURE_INCOMPLETE_BACKENDS = frozenset({"mem0", "graphiti"})

@model_validator(mode="after")
def _fail_closed_deployed_memory(self) -> Self:
    if self.app.environment not in ("staging", "production"):
        return self
    if self.memory.backend in _ERASURE_INCOMPLETE_BACKENDS:
        raise ValueError(
            "MEMORY_BACKEND=" + self.memory.backend + " has no working forget/clear "
            "(adapter returns False/0); deployed environments require postgres"
        )
    if self.memory.cross_encoder_rerank:
        raise ValueError(
            "MEMORY_CROSS_ENCODER_RERANK=true in staging/production: only the "
            "TokenOverlapCrossEncoder stub is wired; no provider is configured"
        )
    return self
```

Почему не только `/ready`: probe-предупреждение не мешает процессу создавать карточки
`forget_memory`/`clear_memory`, а CLI/retention-процессы вообще не поднимают HTTP.
Почему не проверка в `bootstrap._build_memory_port`: она не покрывает job-процессы и
позволяет собрать порт в обход.

Про «без явного провайдера»: нового env-ключа в этой итерации быть не может, поэтому
единственный честный гейт — «стаб не является production-CE». Если позже понадобится
настоящий провайдер, это отдельный PR: ключ `MEMORY_CROSS_ENCODER_PROVIDER` + шаблоны
`env/*` + `test_env_template_parity.py` + валидатор «provider задан, если флаг true».

### Тесты (уже написаны, `xfail strict`)

`tests/unit/test_memory_startup_erasure_gate.py`:

- `test_deployed_environment_refuses_a_backend_without_erasure[staging|production-mem0|graphiti]`;
- `test_deployed_environment_refuses_the_cross_encoder_stub[staging|production]`;
- контроли (зелёные сейчас): `development` + `mem0`, `production` + `postgres`,
  `development` + CE.

### Метрика

`palatium_startup_refused_total{reason}` (counter, закрытый набор
`memory_backend_without_erasure|ce_stub|...`) — регистрируется до raise, чтобы деплой
видел причину в логах/метриках. Плюс строка в `deploy/observability/SLO.md`.

### Влияние и откат

- В текущих `env/.env.staging`, `env/.env.prod` `MEMORY_BACKEND=postgres` и
  `MEMORY_CROSS_ENCODER_RERANK=false` — поведение деплоя не меняется.
- Откат — revert валидатора; env-рычага нет (fail-closed).

---

## 2. Neo4j: стирание текста и retention-класс `neo4j_memory_fact`

### Проблема

1. `_EXPIRE_CYPHER` пишет только `expired_at` (`neo4j_graph_write_port.py:104-109`).
   `forget_memory` вызывает её через `memory_tool_ops.py:314-320`, `clear_user_graph` —
   через `memory_op_worker.py:142`. Текст факта остаётся в узле; `as_of`-выборка его
   вернёт.
2. `MATCH` в `_EXPIRE_CYPHER` фильтрует активную версию (`expired_at IS NULL OR > now`),
   поэтому superseded-версии того же `(user_id, entry_key)` не трогаются вообще.
3. Политика уже маршрутизирует `neo4j_memory_fact` в `anonymize`
   (`domain/policies/retention.py:316-321`) и класс есть в `ALL_RETENTION_CLASSES`
   (`:59`), но `jobs/retention.py:_handlers_for` (`:133-162`) не регистрирует обработчик:
   класс никогда не исполняется.

### Решение

**2.1. Redact, не delete (для `forget`).** Узел и версия нужны битемпоральным связям
(`SUPERSEDES`) и дедупликации `node_id`; удаление узла ломает историю *других* ключей.
Поэтому текст заменяется, а узел остаётся:

```cypher
MATCH (f:MemoryFact {user_id: $user_id, entry_key: $entry_key})
SET f.text = $redacted_text,
    f.redacted_at = datetime(),
    f.expired_at = coalesce(f.expired_at, datetime()),
    f.updated_at = datetime()
RETURN count(f) AS n
```

- Без фильтра активной версии: стираются **все** версии ключа.
- `$redacted_text = '[redacted]'` — константа в доменном порте
  (`domain/graph/write_port.py::REDACTED_FACT_TEXT`), общая для обоих адаптеров; не из
  пользовательского ввода.
- `expire_fact` сохраняет сигнатуру (`GraphWritePort.expire_fact`) и семантику
  «недействителен»; меняется только побочный эффект на текст. Имя можно уточнить до
  `redact_fact`, но это правка доменного порта — отдельный PR с ADR.
- **Фильтра по `expired_at` в Cypher нет** — и это не мелочь: `ACTIVE_FACT_AS_OF_PREDICATE`
  (`domain/graph/temporal.py:23-28`) отдаёт узел, у которого `expired_at > datetime($as_of)`,
  то есть узел, истёкший минуту назад, читается для любого `as_of` раньше этой минуты.
  Поэтому стираются **все** версии ключа (включая унаследованные до фикса), а `expired_at`
  ставится через `coalesce`, чтобы не переписать запланированный срок.
- Возвращаемое значение `expire_fact` — «совпал хотя бы один узел», а не «изменился»:
  повторный forget того же ключа снова вернёт `True` (идемпотентно по тексту). Это
  зафиксировано контрактом и одинаково у обоих адаптеров — иначе паритет-тест сравнивал бы
  разные вещи.
- **Отклонение от первой редакции (осознанное).** Здесь предлагался новый метод порта
  `redact_user_facts(user_id)` с батчами, заменяющий цикл
  `list_active_facts → expire_fact`. Реализовано иначе: цикл оставлен, а redact живёт в
  `expire_fact`. Причина: цикл уже страничный (`_CLEAR_PAGE_LIMIT`), поэтому «одна
  транзакция на тысячи узлов» не возникает, а новый метод — правка доменного порта, которую
  этот же раздел объявляет отдельным PR с ADR. Цена: N адресных запросов на страницу вместо
  одного `MATCH … SET`. Порог для перехода на батч — измеренная p95 `clear_user_graph` или
  жалоба на неё, не «на всякий случай».
- `clear_user_graph` по-прежнему идёт через `expire_fact`, но теперь **не оставляет текст**:
  каждый стираемый факт считается в `palatium_memory_graph_redacted_total{reason="clear"}`,
  forget — `{reason="forget"}` (закрытый набор причин уже существовал, но заполнялся только
  retention).

**2.2. Retention-обработчик.** Новый `Neo4jFactRetentionHandler`
(`infrastructure/retention/neo4j_fact_handler.py`) + порт
`GraphFactRetentionPort` (`domain/ports/retention.py`), потому что `jobs/retention.py`
работает с `session_factory`, а графу нужен драйвер:

- `plan(limit)` — count **PII**-фактов (`contains_pii = true`) старше
  `windows.graph_pii_days` по `created_at`; `execute(limit)` — сначала redact, затем
  (после `anonymize_grace_days`) `DETACH DELETE` по `redacted_at`.
- **Правка к первой редакции этого дизайна**: здесь было «count фактов старше окна», без
  PII-предиката. Это ошибка: `graph_pii_days` — окно класса `memory_pii`, а `memory_pii`
  в `memory.retention_count_expired` отбирает `contains_pii`, не «все строки». Redact всех
  фактов старше 90 дней — не retention, а удаление долговременной памяти. Реализовано
  PII-only; `created_at` остаётся часами (PII-возраст = создание, как у `memory.entries`).
- Узел, у которого `contains_pii` не проставлен (писался до появления поля), читается как
  `false` — тот же `coalesce`, что в `_FIND_ACTIVE_CYPHER`. Обратное («неизвестно = PII»)
  анонимизировало бы весь граф.
- Redact ставит `expired_at = now` безусловно (в §2.1 — `coalesce`): иначе redacted-факт
  продолжает отдаваться в `as_of` как `[redacted]`.
- Регистрация в `_handlers_for`: `build_graph_fact_retention_port(settings)` при
  `graph_query_backend == "neo4j"` и пароле; иначе `_NoGraphRetentionHandler` с
  `detail="not_measured:graph_backend=in_memory"` — класс не «исчезает» из отчёта и не
  выдаёт `candidates=0` за измеренный ноль.
- Драйвер принадлежит запуску: CLI закрывает его в `finally`
  (`jobs/retention.py::_close_graph_retention`); ошибка закрытия не превращает
  завершённый destructive-проход в exit code 3.
- `RETENTION_GRAPH_PII_DAYS` уже существует (`core/config/retention.py:79-84`) — новый
  env-ключ не нужен.
- Индекс `memory_fact_pii_created` (`(contains_pii, created_at)`) добавлен в
  `neo4j_schema._INDEX_STATEMENTS`: без него каждый проход сканирует все узлы графа.
- **Статус**: §2.1 — реализовано (`tests/unit/test_repro_neo4j_fact_erasure.py` без `xfail`;
  паритет in-memory и метрики — `tests/unit/test_graph_fact_text_erasure_parity.py`); §2.2 —
  реализовано (`tests/unit/test_retention_neo4j_handler.py`, `test_retention_job_graph_wiring.py`).
- **Golden-гейт не включён, причина**: в golden-харнессе граф не в контуре
  (`_build_stack` собирается через `make_memory_hitl_stack` — in-memory medium-порт), поэтому
  «после approve-forget текст не возвращается» там проверял бы фейк. Покрытие стоит на
  паритете портов (in-memory повторяет Cypher) и opt-in live-тесте
  `tests/integration/test_neo4j_retention.py`; шов — golden-кейс на `graph_query` появится
  вместе с harness'ом графа.

### Тесты

- `tests/unit/test_repro_neo4j_fact_erasure.py` — `::test_forget_neutralises_the_fact_text_in_the_graph`
  снят с `xfail`: `_EXPIRE_CYPHER` обязан содержать `f.text`, а набор параметров сверяется
  целиком (добавленный `redacted_text` — константа, и это видно в assert'е);
  `::test_retention_registers_a_handler_for_neo4j_memory_fact` снят с `xfail` — регистрация
  закрыта;
- `tests/unit/test_graph_fact_text_erasure_parity.py` — (а) in-memory адаптер стирает текст
  так же, как Neo4j (иначе фейк врёт, а тесты зелёные); (б) второй `expire` — no-op и метка
  сохраняется; (в) `clear_user_graph` считает стёртое под `reason="clear"`; (г) forget —
  под `reason="forget"`, и **не** считает, когда best-effort стирание не удалось
  (отрицательный контроль: метрика не фикция);
- после фикса §2.2: `tests/unit/test_retention_neo4j_handler.py` — plan/execute/grace/batch,
  параметризация Cypher и PII-скоуп; `tests/unit/test_retention_job_graph_wiring.py` — CLI
  закрывает драйвер в `finally`, ошибка закрытия не превращает завершённый проход в exit 3,
  файловый класс граф не открывает;
- **opt-in**: `tests/integration/test_neo4j_retention.py` — написан, гейтится **фикстурой**
  `requires_neo4j` (`tests/integration/conftest.py:45`), а не маркером: `--strict-markers` в
  `pyproject.toml` не знает такого маркера, и канон репозитория — фикстура. Без
  `GRAPHITI_NEO4J_URI/PASSWORD` оба теста честно `skip`. **Живой прогон не выполнялся** (в этой
  среде нет ни контейнера Neo4j, ни креденшелов), поэтому валидность Cypher против реального графа
  пока не подтверждена — это единственное утверждение §2.2, которое держится на фейковом
  транспорте.

### Метрики

`palatium_memory_graph_redacted_total{reason="forget|clear|retention"}`,
`palatium_memory_graph_retention_deleted_total`. Строка в `deploy/observability/SLO.md`.

### Границы

Резервные копии Neo4j, transaction log и реплики не покрываются: redact делает текст
нечитаемым в живом графе, но не переписывает бэкапы. Это надо писать в пользовательском
тексте как «удаляется по политике хранения», а не «уничтожается навсегда».

---

## 3. `embed` упал при `put`: ход не падает

### Проблема

`PostgresMemoryPort.put` ждёт эмбеддинг без `try/except`
(`postgres_memory_port.py:253-257`): отказ провайдера пробрасывается вызывающему. На
горячем пути `put` вызывает `SessionScratchpadService.save` (каждый ход с новыми пинами)
— то есть недоступность embedding-провайдера валит **ход пользователя**. При этом
`search` уже деградирует мягко (`:459-468`, `memory.search.embedding_failed`) —
асимметрия и есть дефект.

### Решение (рекомендуемое): запись без вектора + отложенный backfill

1. В `put` обернуть `embed` в `try/except Exception` (граница процесса, лог без текста):
   при ошибке `embedding = None`, строка пишется как обычно — FTS/токены её видят.
2. Поставить в `memory.ops` op `kind="embed_entry"` (новый элемент
   `MemoryOpKind` в `domain/memory/memory_op_queue.py:24`) с `namespace` + `entry_key`.
   Миграция не нужна: `memory.ops.kind` — `varchar(32)` без CHECK
   (`alembic/versions/o5p6q7r8s9t0_memory_ops_queue.py:34`).
3. `MemoryOpWorker` получает `case "embed_entry"`: читает строку под RLS, считает вектор,
   делает `UPDATE memory.entries SET embedding = :vec WHERE user_id = :uid AND id = :id`
   (под `set_rls_user_scope`). Повторы — существующие lease/fencing/`max_attempts`.
4. Метрики: `palatium_memory_embedding_failed_total{stage="put", error_type}` и
   `palatium_memory_embedding_backlog` (gauge глубины op-очереди по `kind`).
   Лог: `error_type`, без текста записи.

Меньший первый шаг (если менять доменный Literal в этом же PR не хочется): только
`try/except` + метрика, без backfill. Вектор потеряется до следующего `put` того же
ключа; для scratchpad это приемлемо, для фактов — деградация recall. Рекомендуется
сразу (1)+(2)+(3), но (1) можно выкатить отдельно.

### Тесты

- `tests/unit/test_memory_put_embedding_failed.py` — фейковый `EmbeddingPort` кидает,
  фейковая очередь фиксирует `embed_entry`; `put` не бросает и пишет `embedding=None`
  (нужен фейковый session factory либо интеграционный тест — см. ниже).
- `tests/integration/test_memory_put_embedding_failed.py` — одноразовая БД: `put` с
  падающим портом возвращает управление, `get`/`search` (FTS) видят строку, в
  `memory.ops` лежит `embed_entry`; после прогона worker-а `embedding IS NOT NULL`.
- `tests/unit/test_memory_op_worker_embed_entry.py` — handler + retry/dead.

### SLO

Ход не должен падать: `palatium_turn_failed_total{reason}` не растёт на этом пути.
Строка в `deploy/observability/SLO.md`; `docs/slo.md` не трогаем — это не инвариант ответа.

---

## 4. Тихий `MemorySaver` в production

### Проблема

Три независимых fallback-пути:

1. `create_checkpointer`: `ImportError` → `MemorySaver` (`checkpointer.py:143-149`);
2. `create_checkpointer`: любое исключение `pool.open`/`saver.setup` → `MemorySaver`
   (`:159-173`) — только `logger.warning`;
3. `wiring.py:398` и `orchestration/graph.py:67`: если `checkpointer is None`, молча
   создаётся `MemorySaver()`.

В staging/production `postgres_checkpointer_enabled` по умолчанию `true`
(`core/config/settings.py:66-73`), то есть «тихий MemorySaver» — это отказ durability:
история хода исчезает после рестарта, а при нескольких репликах каждая видит свой
checkpoint.

### Решение: fail-fast в deployed env + метрика/health в development

1. Новое исключение `CheckpointerUnavailableError` в `infrastructure/memory/checkpointer.py`.
   В `create_checkpointer` при `settings.app.environment in ("staging", "production")`
   и включённом Postgres-савере — `raise`, а не `return _memory_saver()`. В development
   fallback остаётся (локальная разработка без БД), но пишет метрику.
2. Защитить обходы: в `wiring.py`/`graph.py` при `checkpointer is None` и deployed env —
   тот же `raise`. Иначе fail-fast в фабрике обходится вызовом с `None`.
3. Метрики: `palatium_checkpointer_fallback_total{reason="import_error|setup_error|none_passed",environment}`
   и gauge `palatium_checkpointer_backend{backend="postgres|memory"}`.
4. `/ready` (`presentation/api/routers/health.py`) добавляет `checkpointer` в `checks` и
   `warnings` при `memory` в deployed env (для development — единственный сигнал).
5. Порядок выкатки: сначала метрика+health (наблюдаемость), затем fail-fast — иначе
   неизвестный дефект `saver.setup()` превратит деплой в crash-loop. Оба шага — отдельные
   PR.

### Тесты

- `tests/unit/test_checkpointer_prod_failfast.py` — monkeypatch импорта
  `AsyncPostgresSaver` на `ImportError`: production/staging → `pytest.raises(CheckpointerUnavailableError)`,
  development → `MemorySaver` + `fallback_total{reason="import_error"}`.
- `tests/unit/test_checkpointer_prod_setup_failed.py` — `pool.open` кидает: то же
  поведение для `setup_error`.
- `tests/unit/test_ready_checkpointer.py` — `/ready` отдаёт `degraded` + warning.
- `tests/unit/test_wiring_requires_checkpointer_in_prod.py` — `None` в production → raise.

### Влияние и откат

Откат — revert fail-fast, метрика остаётся. Env-рычага нет: `LANGGRAPH_CHECKPOINT_POSTGRES=false`
в production — существующий явный флаг, но он означает «я сознательно без durability»;
валидатор должен либо запретить его в deployed env, либо требовать явного
`PALATIUM_ALLOW_MEMORY_CHECKPOINTER` (это **новый env-ключ** — вне этой итерации, см.
вопросы).

---

## 5. Порядок работ (каждый пункт — отдельный PR)

1. **Наблюдаемость без изменения поведения:** §4 метрика/health, §1 `/ready` причина,
   §3 метрика `put` (без backfill). Golden-кейс не нужен — поведение не меняется.
2. **Fail-closed старт:** §1 валидатор + удаление xfail-маркеров. Golden-кейс: `forget`
   в mem0 больше не создаёт карточку (конфиг не поднимается) — `tests/golden/`.
3. **Neo4j:** §2 redact + retention handler. Golden-кейс: после `forget` текст не
   находится в графе; запись в `docs/slo.md` (пользовательское обещание изменилось).
4. **`clear`/`forget` fan-out:** §0 `author_user_id` (ADR + миграция + backfill) —
   только после ответа владельца продукта на вопросы §6.
5. **`put` backfill:** §3 (2)+(3) поверх уже выкаченной метрики.
6. **Fail-fast checkpointer:** §4 после периода наблюдения метрики.
7. **Scratchpad ingress (найден аудитом 2026-11-27, реализован):** один гейт `_admitted_slots` —
   `scan_text` + `classify_for_write` на `save`, тот же предикат на `load`
   (`classify_for_read` без метрики write-границы). Golden-гейт не включён по устройству харнесса:
   `tests/golden/` подаёт `MemoryHit` напрямую и сервиса пада в контуре нет, поэтому кейс проверял
   бы фейк; гейт стоит на `tests/unit/test_scratchpad_ingress.py`, запись — в `docs/slo.md` и
   `MASTER_PLAN.md` §3.1.3 п.10.

Definition of Done для каждого PR — по `.cursor/rules/000-answer-constitution.mdc`:
изменённые файлы, `uv run pytest tests/invariants tests/contract -q`,
`uv run pytest tests/golden -q`, diff-объяснение, обновление `docs/slo.md` /
`deploy/observability/SLO.md` при изменении метрик.

## 6. Вопросы к владельцу (без ответа пункт 4 не начинать)

1. **`clear_memory`:** это «только мои user-факты» (текущее поведение, честный текст) или
   «всё, что я сказал, включая треды и организацию»? Второе требует `author_user_id`:
   в org/thread-строках автора сейчас нет, и удаление по owner заденет других людей.
2. **`forget` пинов:** ~~снимать пины во всех тредах пользователя (перечисление через
   `sessions.user_id`) или scratchpad остаётся thread-local по контракту?~~ **Решено и
   реализовано 2026-11-27** (вариант «все треды» для `user`/`org`, тред-скоуп остаётся
   локальным): порт «threads of user» уже существовал (`SessionStore.list_thread_ids`),
   сервису он передан через `MemoryForgetService(session_service=...)`.
3. **Neo4j retention:** hard-delete после grace или хранить redacted-узлы бессрочно ради
   битемпоральной истории? Рекомендация — redact + delete после
   `RETENTION_ANONYMIZE_GRACE_DAYS`, но это меняет `as_of` для прошлых дат.
4. **Checkpointer:** разрешать ли `LANGGRAPH_CHECKPOINT_POSTGRES=false` в production?
   Если да — нужен явный opt-out ключ (новый env-ключ, отдельный PR) и запись в
   `docs/slo.md` о потере durability.
