# SPEC-006 · Наблюдаемость, возможности шлюза, debug-bundle

| | |
|---|---|
| Инварианты | поддержка I1–I12 (без наблюдаемости нарушения не видны) |
| Волна | P0-6 (параллельно) |
| Зависит от | — |
| ADR | 0001 (gateway latency), 0011 (observability/cost contracts) |
| Статус | реализовано (Wave 16–19, 2026-11-19): compose-креды, `verify_observability.py`, `capabilities`/`negotiate`, resolved model в логе, дедуп дропов, OTel GenAI-спаны/атрибуты + `gen_ai.client.*` метрики, `OTEL_CAPTURE_CONTENT` с редакцией PII, `turn_bundle.py` (снапшот + live-тест; секция `resolution` читается из канала состояния) |

## 1. Проблема и что ломается сейчас

```
langfuse-web: "Applying clickhouse migrations failed … CLICKHOUSE_PASSWORD … not URL-encoded"
langfuse-web: "dial tcp: lookup clickhouse: i/o timeout" → "Exiting…"    # 124 рестарта
harness.llm_call model=None
llm.reasoning_effort.dropped ×107, llm.verbosity.dropped ×18
llm.fallback.chain_short primary=gateway hint='Set LLM_FALLBACK_PROVIDERS…'
litellm: "Found 0 MCP servers in database", "loaded 0 search tool(s)"
```

Три следствия: трейсы не сохраняются (диагностика хода невозможна), модель на месте вызова
неизвестна (нельзя отличить «модель плоха» от «вызвали не ту модель»), дропы параметров
происходят молча и повторяются 107 раз. Пока это не починено, любая другая волна обсуждается
на ощущениях.

## 2. Scope

- `docker-compose.yml` — только `clickhouse`, `langfuse-web`, `langfuse-worker`.
- `scripts/verify_observability.py` (новый; Python, не `.sh`: хост разработки — Windows,
  а хост-автоматика в этом репозитории уже Python — `scripts/ci_quality.py`,
  `scripts/check_hooks_health.py`). Режимы: `--static-only` (env + контракт compose) и
  живой (DNS, auth через `CLICKHOUSE_URL`, миграции, рестарты, health Langfuse).
- `src/palatium_ai/infrastructure/llm/capabilities.py` (новый) — факты о возможностях моделей.
- `src/palatium_ai/application/agents/harness.py` — логирование resolved model на месте вызова.
- `src/palatium_ai/core/observability/` — OTel GenAI-атрибуты поверх существующего wrapper.
- `scripts/turn_bundle.py` (новый).

## 3. Вне scope

- Замена Langfuse v3 на v2 (обратно) — запрещено (ADR-0011).
- Новые метрики памяти/контекста (имена — из реестра 040).
- Содержимое промптов в спанах по умолчанию (только при флаге).

## 4. Что уже есть — не дублировать

- `clickhouse` уже имеет `healthcheck` (`wget /ping`, `retries: 24`, `start_period: 60s`) и
  `depends_on: {condition: service_healthy}` у `langfuse-web`/`langfuse-worker`.
  Значит дефект не «нет healthcheck», а DNS/креды: `CLICKHOUSE_URL` и
  `CLICKHOUSE_MIGRATION_URL` заданы без учётных данных, а `CLICKHOUSE_USER`/`CLICKHOUSE_PASSWORD`
  идут отдельными переменными — при сборке URL пароль обязан быть percent-encoded.
- `scripts/lint_observability.py` — линтер атрибутов; новые спаны обязаны его проходить.
- `domain/policies/reasoning_effort.py`, `domain/policies/verbosity.py` — уже владеют
  осями; capability matrix их не заменяет.
- `scripts/find_trace.py` — поиск по трейсам; `turn_bundle.py` дополняет его, не заменяет.

## 5. Контракты

```python
# src/palatium_ai/infrastructure/llm/capabilities.py
class ModelCaps(BaseModel):
    model_config = ConfigDict(frozen=True)

    tier: AbstractModelTier
    resolved_model: str  # напр. "openai/tier-frontier"
    supports_reasoning_effort: bool
    supports_verbosity: bool
    supports_json_schema: bool
    context_limit_tokens: int
    max_output_tokens: int


def negotiate(caps: ModelCaps, requested: LLMParams) -> tuple[LLMParams, tuple[str, ...]]:
    """Возвращает применённые параметры и список dropped.
    Решение «поддерживается ли ось» делегируется существующим политикам
    (reasoning_effort / verbosity), а не переписывается здесь."""
```

OTel GenAI (поверх существующего `tracing.py::async_wrapper`):

```
span invoke_agent (name=palatium.turn)  attrs: gen_ai.conversation.id=thread_id, turn_id, policy_version
  ├─ span chat (на каждый LLM-вызов)    attrs: gen_ai.request.model=<resolved>, gen_ai.provider.name,
  │        gen_ai.usage.input_tokens/output_tokens, gen_ai.response.finish_reasons,
  │        gen_ai.request.temperature, prompt_version, agent_role
  └─ span execute_tool                  attrs: gen_ai.tool.name, mcp.server, rbac.decision, duration
metrics: gen_ai.client.operation.duration, gen_ai.client.token.usage
```

`gen_ai.input.messages` / `gen_ai.output.messages` — только при `OTEL_CAPTURE_CONTENT=true`
и после редактирования PII (020).

Debug bundle:

```
uv run python scripts/turn_bundle.py <turn_id> -o artifacts/bundles/<turn_id>.json
```

Содержит: `messages[]`, `TurnState`, `Resolution`, `WorkerResult` + coverage,
verification-отчёт, tool-вызовы, гейты, `token_by_agent`, `cost_usd_total`, `hop_*`,
`policy_version`, `facts_version`.

Границы контракта (иначе бандл врёт):

- у каждой секции есть `available` + `source`, у недоступной — `reason`. Отсутствие данных
  видно как факт, а не как пустой объект: «Resolution не пишется в state» ≠ «резолвер
  вернул пусто»;
- в артефакт не копируется тело вложения (`fenced_text` считается, но не переносится);
  реплики и текст ответа проходят `redact_text` (020), цитаты evidence — нет, иначе
  I3-кейс перестаёт воспроизводиться. Поэтому бандл — локальный файл, не для публикации
  (путь `artifacts/` уже в `.gitignore`);
- `hop_*`/`token_by_agent`/`cost_usd_total` берутся только из лога `agent.turn.hops`
  (снапшот) и **не** реконструируются по чекпоинту (040). В live-режиме секция
  `observability` честно `available: false`; нули вместо неё читались бы как «ход не
  потратил токенов».

### Реализовано в Wave 16 (2026-11-19)

- `infrastructure/llm/capabilities.py`: `ModelCaps` + `negotiate`. Контекст берётся у
  `model_registry.context_limit_tokens`, потолок вывода — у `finops.pricing.get_tier_model_specs`
  по уже разрешённому алиасу; неизвестный алиас даёт `max_output_tokens=0` («неизвестно»), а не
  выдуманное число. Наборы провайдеров переехали сюда из адаптера — один владелец факта.
- `LLMPort.resolved_model` — обязательное свойство порта. `harness.llm_call` логирует его и в
  нестриминговом, и в стриминговом пути (в стриминге события не было вообще).
- `core/observability/llm_negotiation.py`: `turn_llm_negotiation()` + `report_negotiation()`;
  событие `llm.params.negotiated` с `dropped=[...]`/`reason` — один раз на `(модель, набор
  дропов)` в ходу; вне хода дедуп работает на процесс.
- `supports_json_schema` объявляется поддержанным, пока провайдер не измерен как отвергающий:
  список измеренных отказов пуст, а пред-полётный запрет на догадке был бы вторым мнением о
  решении, которое уже принимает `is_structured_output_unsupported` по фактическому ответу.
- Тесты: `tests/contract/test_capability_negotiation.py`, `tests/invariants/test_model_logged.py`.

### Реализовано в Wave 17 (2026-11-19)

- `core/observability/gen_ai.py` — три уровня дерева §5: `turn_span` (`palatium.turn`), `chat_span`
  (`chat`) и `tool_span` (`execute_tool`). Это контекстные менеджеры, а не декораторы, потому что
  часть атрибутов известна только в процессе: usage и `finish_reason` — после ответа провайдера,
  длительность инструмента — после его вызова. Писать их «потом» по трейсу запрещено (040).
- `gen_ai.provider.name` выводится из транспортного префикса разрешённой модели
  (`openai/gpt-4o` → `openai`), потому что порт не несёт провайдера отдельным фактом, а угадывать
  вендора по имени тира было бы выдумкой. Алиас без префикса честно даёт `unknown`.
  `gen_ai.request.model` — всегда разрешённая модель (`harness._logged_model`), не тир агента.
- Подключение на местах: `IntentGraphRunner.run_graph`/`stream_graph` открывают `turn_span`
  рядом с `turn_token_usage()`; `Harness._llm_generate_once`/`_stream_once` — `chat_span` вокруг
  самого вызова (оба пути, включая стриминговый); `ToolExecutor.try_execute` — `tool_span` и на
  разрешённый вызов, и на отказ RBAC (`rbac.decision=deny`), иначе отказ виден только в логе.
- `OTEL_CAPTURE_CONTENT` (+ `ObservabilityConfig.otel_capture_content`, все env-шаблоны) включает
  `gen_ai.input.messages`/`gen_ai.output.messages`. Содержимое проходит `redact_text` +
  `scrub_pii(profile="observability", style="angle")` и обрезается до 20 000 символов. Флаг
  действует только в `development`: вне его `setup_observability` его игнорирует и пишет
  `otel.capture_content.misconfigured` — 020 запрещает текст транскрипта в трассах, и
  «предупредили, но включили» было бы нарушением, а не настройкой.
- Метрики `gen_ai.client.token.usage` и `gen_ai.client.operation.duration` (имена — из OTel GenAI
  semconv, не из реестра `palatium_agent_*`) пишутся из тех же спанов; инструменты создаются один
  раз на процесс. `otel.setup_otel_metrics` поднимает OTLP/HTTP-экспортёр на sibling-URL
  (`…/v1/traces` → `…/v1/metrics`, чистая `derive_metrics_endpoint`); иной путь не угадывается и
  оставляет метрики без экспортёра с явным `otel.metrics.disabled`.
- Тесты: `tests/contract/test_otel_attrs.py` (14: дерево и атрибуты всех трёх уровней, запрет и
  редакция содержимого, no-op без трассировки, один `chat` на вызов harness, спан отказа RBAC).

### Реализовано в Wave 18 (2026-11-19)

- `scripts/turn_bundle.py` — два режима с одним чистым ядром `build_bundle(state, …)`:
  `--snapshot <file>` (детерминированно, так работает PR-тест) и живой (чекпоинт через
  `PostgresSaver` по DSN из `Settings`, MCP-вызовы — `McpToolCallRepository` по `thread_id`).
  Ядро zero-I/O, поэтому контракт проверяется без БД.
- Секции бандла: `messages`, `turn_state`, `resolution`, `attachments`, `worker` (+`measured`),
  `verification`, `gates`, `answer`, `tool_calls`, `observability`; плюс `_absent_channels` —
  список каналов, которых в снапшоте нет.
- Чтение канала — через `model_validate` в доменную модель: несовпадение схемы даёт
  `BundleError` с именем модели, а не «данных нет» (молчаливый `None` соврал бы в самую
  опасную сторону).
- Whitelist полей лога (`_OBSERVABILITY_KEYS`) — незнакомые ключи не попадают в артефакт;
  секреты в репликах/ответе заменяются `redact_text`; `fenced_text` вложения только измеряется.
- **Идентификаторы не редактируются (2026-11-20).** `trace_id`/`turn_id`/`task_id` и прочие
  join-ключи хода проходят границу редакции байт-в-байт: `core/logging/processors.py`
  (`_IDENTIFIER_FIELDS`) не применяет PII-маску к их значениям, а реестр 020
  (`detectors.identifier_spans`) не даёт `phone`/`card` занять спан UUID (8-4-4-4-12) и
  `uuid4().hex` (32 hex). Без этого UUID с полностью цифровой первой группой
  (`31143920-9965-…`) становился `<phone>-42c6-…`, и бандл по `--trace` собирал два хода
  вместо одного. Правило семантическое, не по суффиксу `*_id`: `tax_id` — класс PII (УНП),
  он по-прежнему маскируется. Тесты: `tests/unit/test_observability_redaction.py`,
  `tests/unit/test_observability_logger_redacts.py`, `tests/unit/test_pii_registry.py`.
- Тесты: `tests/contract/test_turn_bundle_contract.py` (18), `tests/live/test_turn_bundle_live.py`
  (маркер `live`, `PALATIUM_BUNDLE_TURN_ID`). Фикстура-снапшот — `tests/fixtures/turn_bundle/refusal.json`.

Осталось по спеке: живой прогон `verify_observability.py` (nightly, §8).

`resolution` в живом ходе появился (Wave 19, 2026-11-19): резолвер пишет исход в канал
`AgentGraphState.file_reference_resolution`, и `load_live_snapshot` берёт секцию оттуда
(`scripts/turn_bundle.py:_resolution_payload`). Ход, сыгранный до этой волны, секции не даёт —
тогда она по-прежнему `available=false` с причиной, а не пустым объектом.

## 6. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| Правка compose минимальна: креды в URL + явный `hostname`/сеть | healthcheck и `depends_on` уже есть; менять их — лечить не тот слой | «Добавить ещё один healthcheck/`restart: always`» |
| `ModelCaps` хранит только факты о модели; поведение — в существующих политиках | Дублирование логики дропов создаст второе мнение (050) | `negotiate` со своей таблицей «что дропать» |
| `harness` логирует `resolved_model` на месте вызова | `model=None` — нарушение 040 («никогда потом»); resolved модель уже известна в `factory.py` | Пост-фактум реконструкция по спанам |
| Одинаковые дропы — один `info` на старте | 107 записей на сессию — шум, скрывающий реальные проблемы | Логировать каждый вызов |
| Bundle — файл, не таблица | Диагностика должна работать без БД | Отдельная схема для «архива хода» |

## 7. Gherkin

```gherkin
Feature: Наблюдаемость пригодна для диагностики

  Scenario: Langfuse жив
    When выполняется uv run python scripts/verify_observability.py
    Then clickhouse доступен по DNS, миграции применены, langfuse-web не перезапускался 5 минут

  Scenario: Модель видна на месте вызова
    When выполняется любой LLM-вызов
    Then harness.llm_call.model != None и равен resolved_model
    And спан chat содержит gen_ai.request.model и gen_ai.usage.*

  Scenario: Дроп параметров объясним
    Given tier не поддерживает reasoning_effort
    When запрос содержит reasoning_effort="high"
    Then событие llm.params.negotiated содержит dropped=["reasoning_effort"] и reason
    And повторных одинаковых событий в одном ходу нет

  Scenario: Bundle воспроизводит баг
    When запускается turn_bundle для хода с отказом
    Then в архиве есть messages, Resolution, WorkerResult и причина отказа

  Scenario: Секреты не утекают в спаны
    Given OTEL_CAPTURE_CONTENT=false
    Then в спанах нет содержимого сообщений
```

## 8. Тесты

- `tests/contract/test_otel_attrs.py` — обязательные атрибуты на трёх уровнях спана.
- `tests/contract/test_capability_negotiation.py` — матрица «поддерживает / не поддерживает».
- `tests/invariants/test_model_logged.py` — `model is not None` на каждом вызове.
- `tests/contract/test_turn_bundle_contract.py` — секции/`available`+`reason`, редакция
  секретов, отсутствие тела вложения, измеренная неполнота, whitelist observability, CLI.
- `tests/live/test_turn_bundle_live.py` — живой чекпоинт под маркером `live`
  (`PALATIUM_BUNDLE_TURN_ID`); в PR CI не выбирается.
- `scripts/verify_observability.py` — живой прогон после подъёма профиля; в PR CI выполняется
  только `--static-only` (env + контракт compose). Полный живой прогон в CI требует поднимать
  ClickHouse + Langfuse + MinIO на каждый PR — это выносится в отдельный nightly job
  (причина отсрочки: стоимость и время, а не «не нужно»).

## 9. DoD

Дерево спанов одного хода и вывод `turn_bundle` для кейса, где ответ был отказом;
`langfuse-web` без рестартов 5 минут; `llm.fallback.chain_short` не повторяется.

## 10. Enforcement

I-поддержка: тесты атрибутов и `test_model_logged` в `ratchet.json` вместе с SPEC-001…005.
Отключение трассировки «чтобы не мешала» — нарушение 040 и конституции (§Запрещено).

## 11. Открытые вопросы

1. `LLM_FALLBACK_PROVIDERS` в `env/.env.example` отсутствует как обязательная переменная —
   добавить или считать staging-only требованием?
   — **решено (Wave 0, 2026-11-18): добавить в `env/.env.example` как необязательный блок с
   пустым значением и комментарием.** Обязательной переменной не делать: пустой список —
   валидная конфигурация (fallback выключен), а обязательность заставила бы каждый локальный
   `.env` объявлять то, что ему не нужно. Валидация: неизвестный провайдер в списке — ошибка
   старта, а не тихое игнорирование.
2. Нужен ли `turn_bundle.py` доступ к БД в CI (тест на реальном ходе) или достаточно
   фикстуры-снапшота?
   — **решено (Wave 0, 2026-11-18): по умолчанию фикстура-снапшот, плюс один тест с реальным
   ходом под маркером `live`.** PR CI остаётся детерминированным; `live`-тест ловит расхождение
   схемы снапшота с реальным состоянием в nightly. Дублировать оба варианта в PR-гейте нельзя:
   БД в PR CI — это флейки, а не покрытие.

## 12. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc, 040, ADR-0011
и docs/specs/SPEC-006.md.
Реализуй спеку целиком: compose-фикс → verify_observability.py → capabilities →
логирование resolved model → OTel-атрибуты → turn_bundle.
Запрещено: отключать трассировку, писать PII в спаны без редакции, дублировать
логику reasoning_effort/verbosity, менять healthcheck, который уже работает.
Сначала покажи план и список сигнатур. После реализации: дерево спанов,
вывод turn_bundle, diff-объяснение построчно (я junior).
```
