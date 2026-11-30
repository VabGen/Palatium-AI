# Grounded answer projection (A-серия)

Статус: A0–A1, A3–A5 реализованы (A5-фронт закрыт 2026-11-21); A2 — серверная часть
реализована, раскатка остаётся за владельцем выкатки. Владелец решения — ADR-0014.

## Проблема по фактам

- `WorkerResult` уже измеряет findings и evidence (I1), но `FormatterInput` получал
  только `worker_summary` — строку. Документ собирал LLM-форматер, поэтому цитаты
  воркера в ответ не проецировались, а пересказывались.
- При `worker_findings_count=0` форматер получал пустой/неинформативный source и
  писал прозу «из головы»; `analysis_too_few_headings` при этом проверял раскладку,
  а не наличие evidence.
- `schema_first` при `ValidationError`/`LLMJSONError` уходил в `_run_legacy`, то есть
  менял контракт `json_schema` на свободный Markdown — тихая деградация, которую
  запрещает I9/I18.
- Первый SSE-кадр (`hop`) появлялся только на старте узла графа: до воркера
  пользователь не видел, что именно понято.

## Решение

Единственный контракт ответа остаётся `ContentDocument` (ADR-0005/0006). Меняется
**источник** документа: findings воркера проецируются в блоки детерминированно, а не
пересказываются вторым LLM-проходом.

| Шаг | Что делает | Где |
|---|---|---|
| A0 | Спека + ADR-0014 + индекс | этот файл, `docs/adr/0014-...` |
| A1 | `GroundedAnswerPolicy`: что вообще можно рендерить из `WorkerResult` | `domain/policies/grounded_answer.py` |
| A2 | `WorkerResult` → `ContentDocument` без LLM; `response_shape` перестаёт быть тотальным блокером writer=worker | `application/agents/formatter/grounded_render.py`, `domain/policies/presentation.py` |
| A3 | schema repair по той же схеме; `_run_legacy` только для `StructuredOutputUnsupportedError` | `application/agents/formatter/agent.py` |
| A4 | Гейт формы: evidence/sections/missing вместо числа заголовков | `GroundedAnswerPolicy.validate_shape` + `_record_shape_verdict` |
| A5 | `lead`-кадр до воркера, ноль LLM | `application/agents/formatter/lead.py`, `nodes.weaving_node`, `web/` |

Закрыто 2026-11-21: клиентская часть `lead` (`onLead` в `web/src/api/client.ts`,
подпись ожидания в `ThinkingIndicator`/`ChatShell`) и причина прошлого блока — ложное
срабатывание `beforeReadFile`: `bearer_token` теперь требует token-shaped строку
(пол 12 символов) в `core/security/secret_scanner.py` и его зеркале
`.cursor/hooks/lib/secret_patterns.py`; parity и канарейки — `check_hooks_health.py`.

Открытый шов: **раскатка A2**. `ANSWER_WRITER_MODE=worker` + sticky
`ANSWER_WRITER_ROLLOUT_PCT=5..10` включаются владельцем выкатки после замера
`hitl_choice_cards_minted / turns` против базлайна 2.94 %; метрика инструментована
(`palatium_hitl_choice_cards_total{promoted_from}`), значения ещё не сняты.
Процедура включения (diff env, PromQL, критерии go/no-go, откат одной переменной) —
`docs/runbook.md` §18.

## Границы

В scope: A0–A5, тесты unit/contract/golden, фронтенд-обработка `lead`.

Вне scope:

- второй контент-контракт (`AnswerDocument`/`AnswerBlock`) — запрещён ADR-0005/0006;
- K-серия (`DocumentDraft`/`Slot`/`DraftVariant`, DOCX-экспорт) — отдельная спека;
- новые агенты/ноды, промпт «пиши красивее»;
- удаление `analysis_too_few_headings` — остаётся диагностикой раскладки;
- изменение `JavaEdms`.

## DoD

1. `uv run pytest tests/invariants tests/contract -q` — зелёные; ратчет не откатывается.
2. `uv run pytest tests/golden -q` — золотой ход «findings → документ» без LLM.
3. `ruff check`, `ruff format --check`, `mypy --strict`, `pytest` — зелёные.
4. Новые тесты: truth-table `GroundedAnswerPolicy`, рендер не теряет findings,
   schema-fail не вызывает `text`, `lead` раньше первого `hop` воркера.
5. Затронутые инварианты: I1/I2/I3 (evidence), I9/I18 (json_schema), I11 (writer),
   I19 (измеренный `WorkerResult`) — без новых инвариантов и без правки конституции.

## Принуждение

- `GroundedAnswerPolicy` — чистый домен: ни одного I/O, тесты без моков.
- `render_grounded_document` возвращает `None`, если политика не разрешает рендер;
  вызывающий обязан уйти в существующий LLM-путь, а не в пустой документ.
- `schema_first` не имеет ветки `-> _run_legacy` по ошибке схемы; единственный
  законный переход — `StructuredOutputUnsupportedError` (провайдер не умеет
  `json_schema`, это факт возможностей).
- `lead` эмитится только при наличии `TurnSseBridge` (process_stream) и один раз
  за ход; нестриминговый путь не меняется.

## Откат

- `ANSWER_WRITER_MODE=formatter` — writer снова formatter.
- `ANSWER_WRITER_ROLLOUT_PCT=0` — canary выключен, поведение прежнее.
- `FORMATTER_SHAPE_PRECHECK` не трогаем: A4 — метрика, а не блокировка.
