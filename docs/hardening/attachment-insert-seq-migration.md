# `attachments.insert_seq`: цена бэкфилла и как её проверить до применения

Миграция `p6q7r8s9t0u1` (`alembic/versions/p6q7r8s9t0u1_attachment_insert_seq.py`)
добавляет `palatium_ai.attachments.insert_seq bigint NOT NULL DEFAULT nextval(...)` и
заполняет его `row_number() OVER (ORDER BY created_at ASC, id ASC)` — это воспроизводит
прежний порядок `(created_at DESC, id DESC)`, поэтому карточка выбора файла после
развёртывания не переставляется.

Документ отвечает на один вопрос: **что произойдёт с большой таблицей**. Ничего не
меняет и не запускает; все запросы ниже — read-only.

## Что именно берёт блокировку

| Шаг миграции | Блокировка | Время |
|---|---|---|
| `ADD COLUMN insert_seq bigint` (nullable, без default) | `ACCESS EXCLUSIVE` (метаданные) | миллисекунды |
| `UPDATE … SET insert_seq = row_number() …` | `ACCESS EXCLUSIVE` на **всю** транзакцию | пропорционально числу строк |
| `ALTER COLUMN … SET NOT NULL` | `ACCESS EXCLUSIVE` + полный проход по таблице | ещё один проход |
| `CREATE SEQUENCE`, `setval`, `SET DEFAULT`, `GRANT` | короткие | миллисекунды |

Alembic выполняет миграцию одной транзакцией, поэтому `ACCESS EXCLUSIVE` держится от
`ADD COLUMN` до `COMMIT`. `ACCESS EXCLUSIVE` конфликтует **и с `SELECT`**: пока идёт
бэкфилл, таблицу `attachments` не читает никто. Это не «блокировка на запись», это
остановка чтений по таблице.

Кроме блокировки, `UPDATE` переписывает каждую строку и пишет WAL: объём WAL ≈ 2× размер
строки (старая версия + новая), плюс autovacuum позже. На локальном SSD ориентир —
50 000–200 000 строк/с; сетевой диск/слабое IOPS дают нижнюю границу.

## Оценка до применения

```sql
-- rows, heap + indexes on disk
SELECT count(*) AS rows,
       pg_size_pretty(pg_total_relation_size('palatium_ai.attachments')) AS total_size,
       pg_size_pretty(pg_relation_size('palatium_ai.attachments'))       AS heap_size
FROM palatium_ai.attachments;

-- кто уже держит таблицу и кто ждёт (не запускать миграцию при lock waiters)
SELECT pid, state, wait_event_type, left(query, 80) AS query
FROM pg_stat_activity
WHERE state <> 'idle'
ORDER BY query_start;

-- самая старая открытая транзакция
SELECT max(now() - xact_start) AS oldest_xact FROM pg_stat_activity WHERE xact_start IS NOT NULL;
```

Порог, за которым миграцию **не** запускают как есть:

* `rows < 1_000_000` и `total_size < 1 GiB` → односторонний путь миграции приемлем
  (десятки секунд, окно простоя объявляется заранее);
* иначе → батчевый путь ниже. Оценка: `rows / 100_000` секунд на `UPDATE` +
  столько же примерно на `SET NOT NULL`; для 10 млн строк это уже минуты, а не секунды.

Запускать подсчёт нужно за guard'ом, как любую команду `psql` (хук
`.cursor/hooks/db-write-guard.py` не разбирает SQL на «read-only» и требует guard для
любого `psql`):

```powershell
uv run python scripts/db_target_guard.py && psql $env:DATABASE_URL -c "SELECT count(*), pg_size_pretty(pg_total_relation_size('palatium_ai.attachments')) FROM palatium_ai.attachments;"
```

(`&&` — PowerShell 7+. В Windows PowerShell 5.1 guard и `psql` разделяются `;`/`if ($?)`,
но тогда хук видит только guard и `psql` в отдельных сегментах — порядок всё равно
«guard раньше инструмента».)

## Батчевый путь (большая таблица)

Порядок важен: колонка сначала nullable и **без** default, иначе новые строки получат
значения раньше, чем закончится бэкфилл, и `row_number()` разойдётся с последовательностью.

1. Метаданные (быстро, `ACCESS EXCLUSIVE` на мгновение):

   ```sql
   CREATE SEQUENCE IF NOT EXISTS palatium_ai.attachments_insert_seq_seq;
   ALTER TABLE palatium_ai.attachments ADD COLUMN IF NOT EXISTS insert_seq bigint;
   ```

2. Батчи по 10 000 строк, каждый — отдельная транзакция (вне Alembic, по cron/руками).
   `FORCE ROW LEVEL SECURITY` снимается на время бэкфилла и возвращается сразу после —
   иначе владелец таблицы «не видит» строк и `UPDATE` тихо меняет ноль:

   ```sql
   ALTER TABLE palatium_ai.attachments NO FORCE ROW LEVEL SECURITY;

   WITH batch AS (
     SELECT id, row_number() OVER (ORDER BY created_at ASC, id ASC) AS rn
     FROM palatium_ai.attachments
     WHERE insert_seq IS NULL
     ORDER BY created_at ASC, id ASC
     LIMIT 10000
   )
   UPDATE palatium_ai.attachments AS a
   SET insert_seq = (SELECT coalesce(max(insert_seq), 0) FROM palatium_ai.attachments) + batch.rn
   FROM batch
   WHERE a.id = batch.id;

   ALTER TABLE palatium_ai.attachments FORCE ROW LEVEL SECURITY;
   ```

   Повторять, пока `SELECT count(*) FROM palatium_ai.attachments WHERE insert_seq IS NULL`
   не станет `0`. Строки, вставленные во время бэкфилла, тоже `NULL` и попадут в
   следующий батч — они самые новые и получат наибольшие номера, что и требуется.

3. Закрыть инвариант без долгого `ACCESS EXCLUSIVE`: `CHECK … NOT VALID`, затем
   `VALIDATE CONSTRAINT` (только `SHARE UPDATE EXCLUSIVE` — чтения и записи идут),
   и лишь после этого `SET NOT NULL` (он использует уже валидное ограничение и не сканирует
   таблицу):

   ```sql
   ALTER TABLE palatium_ai.attachments
     ADD CONSTRAINT attachments_insert_seq_not_null CHECK (insert_seq IS NOT NULL) NOT VALID;
   ALTER TABLE palatium_ai.attachments VALIDATE CONSTRAINT attachments_insert_seq_not_null;
   ALTER TABLE palatium_ai.attachments ALTER COLUMN insert_seq SET NOT NULL;
   ALTER TABLE palatium_ai.attachments DROP CONSTRAINT attachments_insert_seq_not_null;
   ```

4. Последовательность и default:

   ```sql
   SELECT setval('palatium_ai.attachments_insert_seq_seq',
                 coalesce((SELECT max(insert_seq) FROM palatium_ai.attachments), 0) + 1,
                 false);
   ALTER TABLE palatium_ai.attachments
     ALTER COLUMN insert_seq SET DEFAULT nextval('palatium_ai.attachments_insert_seq_seq');
   GRANT USAGE, SELECT ON SEQUENCE palatium_ai.attachments_insert_seq_seq TO palatium_app;
   ```

5. Alembic-миграцию после ручного бэкфилла не накатывать «как есть»: либо пометить ревизию
   применённой (`alembic stamp p6q7r8s9t0u1`) после проверки, что колонка/default/
   последовательность/`GRANT` совпадают с миграцией, либо оставить миграцию односторонней
   и выполнить её в объявленное окно. Выбор — за владельцем стенда; downgrade обеих веток
   удаляет колонку и последовательность.

## Проверка после

```sql
SELECT count(*) FILTER (WHERE insert_seq IS NULL) AS nulls,
       count(*) AS rows,
       min(insert_seq), max(insert_seq)
FROM palatium_ai.attachments;

-- порядок чтения: новые сверху, внутри секунды — позже вставленный
SELECT id, created_at, insert_seq
FROM palatium_ai.attachments
WHERE thread_id = :thread_id
ORDER BY created_at DESC, insert_seq DESC;
```

Тест, который держит контракт на настоящем Postgres:
`tests/integration/test_attachment_insert_seq.py` (равный `created_at`, backfill,
конкурентные вставки).
