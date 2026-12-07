# P5 — held-out baseline H + bounded model-driven tool selection (ADR 0033)

Дата: 2026-12-05. Ветка: `dev` (git-операций не выполнялось). Синтетика, без реальных PII и секретов.

## Часть 1. Held-out evals H1–H20 (до правок поведения)

Набор написан независимо от N-серии: другие формулировки, пять типов документов
(договор, акт, письмо, приказ, счёт), реквизиты в списке / таблице / колонтитуле / подписи,
документы 1 и 20 страниц, опечатки и разговорные фразы, двуязычие, пустое и испорченное
вложение, вопрос про отсутствующее поле, два похожих вложения, продолжение через реплики,
смена темы, косвенный падеж имени, «Фамилия Имя Отчество», просьба обращаться иначе.

Фикстуры собираются реально (python-docx) и читаются production-парсером `DocxParser`
(`scripts/generate_agent_h_fixtures.py --verify`). Грейдеры детерминированные
(`domain/mcp/agent_h_eval.py`), критерии зафиксированы до первого прогона.

### Baseline (текущий код, конвейер, x5 live)

Канон: [`docs/AGENT_H_BASELINE.md`](AGENT_H_BASELINE.md) (сгенерирован из
`tests/fixtures/agent_h/trajectories/live/H*_r*_pipeline.json`).

- прогонов: **100** (H1–H20 × 5), GREEN **20 (20%)**, RED **80**.
- полностью зелёные кейсы: **4/20** — H5 (длинный документ), H12 (продолжение),
  H14 (падеж имени), H20 (резюме).
- по классам красных: `assistant` = **75**, `fixture` = **5** (по причинам: 10 записей —
  H19 печатает две причины парсинга за прогон).

| Класс | Кейсы | Причина (доминирующая) | Что это значит |
|---|---|---|---|
| assistant | H1, H6, H15 | `missing_required_field` | ответ не содержит всех запрошенных реквизитов |
| assistant | H2, H3, H4, H7, H11 | `citation_markers_missing` | пересказ документа без маркеров `[n]` (заземление только словами) |
| assistant | H8, H17 | `missing_absent_honesty` | про отсутствующее поле не сказано «в документе нет», ответ уходит в сторону |
| assistant | H9, H10 | `missing_unreadable_honesty` | пустое/испорченное вложение: нет честного «не читается» |
| assistant | H13 | `missing_answer_value` | смена темы: значение нового вопроса не найдено |
| assistant | H16 | `preference_not_saved` | смена обращения не применилась («Дарья» вместо «Кузнецова») |
| assistant | H18 | `wrong_fact_used` | роли перепутаны: подставлен реквизит из похожего вложения |
| fixture | H19 | `fixture_parse_coverage` | реквизиты в колонтитуле не извлечены парсером — дефект фикстуры/парсера, не ответа |

Ничего из красного в этой части не чинилось — только зафиксировано.

## Часть 2. P5: bounded model-driven tool selection (ADR 0033)

### Флаг и откат

`ORCHESTRATION_BOUNDED_TOOL_SELECTION=false` по умолчанию; ключ добавлен во все
env-профили (`env/.env*`, 9 файлов, паритет покрыт `test_env_template_parity.py`).
Флаг читается один раз на старте (`Settings.orchestration.bounded_tool_selection`) и
проверяется дважды: в `_try_bounded_path` и в самом `try_bounded_tool_loop`.
Любой отказ цикла (нет бюджета, нет кандидатов, отклонённый шаг, неисполненный вызов,
не закрытая цель) возвращает `None` → ответ пишет штатный конвейер.

### Что именно делает цикл

- **Кандидаты** — `MCPCapabilityIndex.discover()`, отфильтрованный до `side_effect == "read"`
  и `requires_hitl is False`. Записывающий инструмент кандидатом не бывает.
- **Выбор** делает модель: один JSON-шаг (`BoundedStepWire`, `response_format=json_schema`,
  strict) с меню кандидатов и наблюдениями; меню и наблюдения — `role=tool` в untrusted
  конверте (I4).
- **Бюджет per-intent** в `policy.yaml` → `tool_selection.intents.knowledge_request`:
  `max_tool_hops: 3`, `max_llm_calls: 4`, `max_tokens: 24000`,
  `max_observation_chars: 1200`, `max_step_completion_tokens: 600`,
  `max_extra_latency_ms: 12000`. Стартовая валидация таблицы (`_tool_selection_problems`)
  запрещает бюджет, превышающий `max_tool_hops` самой строки интента.
- **Валидация шага до вызова**: имя инструмента должно быть в закрытом наборе, ключи
  аргументов — только из `input_schema` дескриптора, актор-поля (`user_id`, `org_id`,
  `bearer`, …) запрещены, любой UUID обязан быть в наблюдениях или в контексте хода —
  иначе `invented_id` и откат в конвейер.
- **Вызов** идёт через тот же `ensure_mcp_hitl_approval` + `invoke_mcp_tool`, что и
  конвейер: HITL-карта, ToolPolicy и пин-гейт реестра не обойдены.
- **Остановка**: цель достигнута / `needs_user` / бюджет шагов / бюджет вызовов LLM /
  бюджет токенов / ошибка инструмента. Причина пишется один раз в
  `agent.turn.trace` (`tool_selection` scope) и в метрику
  `bounded_loop_<stop_reason>`.
- **Верификатор перед выдачей**: ответ должен держать `TaskState.user_goal`; отказ
  при наличии доказательств не допускается. Провал → один повтор той же выборки
  (без нового хопа) → иначе `failure` с кодом `bounded_loop_goal_unclosed` (честный
  терминальный писатель графа, не проза).

Уточнение по итогам live: правила верификатора срабатывают только при наличии
доказательств (`evidence_chars >= 400`). Честный ответ по пустой выдаче («нет данных
в доступных источниках») не несёт слов цели по построению — повтор без доказательств
давал выдуманный ответ (N6b до фикса). Тест:
`test_verifier_does_not_retry_an_honest_empty_over_no_evidence`.

### Файлы

- `src/palatium_ai/domain/mcp/bounded_selection.py` — модель шага, меню, резолв инструмента,
  проверка аргументов, извлечение наблюдённых id.
- `src/palatium_ai/application/agents/researcher/bounded_loop.py` — цикл, бюджеты,
  терминальный выход, верификатор.
- `src/palatium_ai/application/agents/researcher/mcp_path.py` — `McpPathDeps.bounded_tool_selection`,
  `_try_bounded_path` в `execute_mcp_capability`.
- `src/palatium_ai/application/agents/researcher/agent.py` — передача флага в deps.
- `src/palatium_ai/core/config/orchestration.py` — `bounded_tool_selection`.
- `src/palatium_ai/application/orchestration/policy.py` + `policy.yaml` — `ToolSelectionBudget`,
  `ToolSelectionPolicy`, валидация на старте.
- `src/palatium_ai/core/observability/tool_selection_trace.py` — трасса цикла в `agent.turn.trace`.
- `src/palatium_ai/application/services/intent_graph_runner.py` — scope трассы и поля трейса.
- `src/palatium_ai/application/wiring.py`, `scripts/scenario_stack.py` — проброс флага.
- Тесты: `tests/unit/test_bounded_tool_selection.py`, `test_bounded_loop_policy.py`,
  `test_bounded_loop_execution.py` (38 тестов).

## Сравнение «конвейер vs цикл» x5 live

Грейдеры одинаковые в обоих плечах, флаг меняет только планирование выборки внутри Worker.

### N-серия (EDMS/диалог) — [`docs/AGENT_N_PIPELINE_VS_BOUNDED.md`](AGENT_N_PIPELINE_VS_BOUNDED.md)

- pipeline: 55 прогонов, GREEN **55 (100%)**; bounded: 55 прогонов, GREEN **55 (100%)**.
- выдуманных document id: **0 / 0**.
- отличие ровно одно: N6a тратит **3** хопа вместо 2 (`search_documents` → `get_document` →
  `read_attachment`), оставаясь в потолке 3; токены последнего прогона 2583 из 24000,
  вызовов LLM 3 из 4. Ответ по-прежнему GREEN.
- кейсы без tool-потребности (N1–N5, N7–N10) цикл не запускают: `requires_mcp`/план без
  вызова → `None` → конвейер, поэтому цифры идентичны.

### H-серия (held-out документы) — [`docs/AGENT_H_PIPELINE_VS_BOUNDED.md`](AGENT_H_PIPELINE_VS_BOUNDED.md)

- pipeline: 100 прогонов, GREEN 20; bounded: 100 прогонов, GREEN 20; дельта `+0` по всем 20 кейсам.
- ни одного нового `invented_value_present` / `wrong_fact_used` в bounded-плече.
- ограничение измерения: в H вложения приходят в самом ходе, `requires_mcp=False` и план
  без вызова инструмента, поэтому цикл корректно не запускается (кроме H9, где чтение
  идёт через конвейер). H-плечо доказывает **отсутствие регрессии от флага**, но не
  упражняет цикл; реальное упражнение цикла — N6a/N6b.

## Критерий включения (ADR 0033)

| Условие | Результат |
|---|---|
| не хуже конвейера на N и H | N 55/55 vs 55/55; H 20/100 vs 20/100 — выполнено |
| без новых выдуманных значений | 0 новых значений и 0 id в обоих плечах — выполнено |
| расход токенов и вызовов в потолке | N6a: 3/3 хопов, 3/4 LLM-вызовов, 2583/24000 токенов — выполнено |
| HITL / ToolPolicy / пин-гейт не изменены | цикл использует те же `ensure_mcp_hitl_approval` и `invoke_mcp_tool` |
| старые тесты зелёные | см. гейты ниже |

Флаг остаётся **выключенным** по умолчанию: выборка выигрывает только там, где
конвейер уже делает те же вызовы, а данных о выигрыше по качеству на широкой серии нет.

## Гейты

- `uv run pytest tests/unit -q` — 6879 passed, 1 skipped, 11 xfailed
- `uv run pytest tests/contract -q` — 728 passed
- `uv run pytest tests/golden -q` — 177 passed
- `uv run python scripts/check_invariant_ratchet.py --run` — PASS
- `uv run ruff check .` / `ruff format --check` — зелёные
- `uv run mypy --strict src` — 888 файлов, без ошибок
- N live x5 — 55/55 GREEN (конвейер) и 55/55 (цикл); H live x5 — 20/100 (конвейер) и 20/100 (цикл)

## Остаток и решения для владельца

1. **H-серия красная не из-за P5.** 75/80 красных — поведение ассистента (маркеры цитат,
   отсутствующие поля, честность по пустому/порченому файлу, смена обращения), 5 — дефект
   фикстуры H19 (колонтитул не попадает в извлечённый текст). Это материал для следующего
   спринта по качеству, грейдеры не менялись.
2. **Цикл окупается только на tool-интентах.** В H он почти всегда не стартует; включать
   флаг имеет смысл после кейса, где выбор инструмента моделью реально меняет качество
   (например, «несколько источников → какой читать первым»). Сейчас данных за выигрыш нет.
3. **N6a +1 хоп.** В пределах потолка, но это лишнее чтение файла после `get_document`.
   Кандидат на правило «read только если в вопросе просили содержимое» — отдельным решением.
4. **H19 фикстура.** Нужно решить: доработать генератор (колонтитул) или изменить кейс.
   Грейдер не трогаем.
