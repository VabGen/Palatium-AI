# Почему инструменты СЭД не вызываются: диагностика 25 кейсов и ограниченный цикл (S1)

**Статус:** диагностика + эксперимент. Продукт не менялся: ни `src/palatium_ai/application/**`,
ни `mcp_servers/**`, ни схемы/pins/Host/`policy.yaml`, ни грейдеры H/N/G/S. Git-операций не было.
**Дата:** 2026-12-07. **Набор:** S1–S60 (`src/palatium_ai/domain/mcp/agent_s_eval.py`, `agent-s/1`).
**Харнесс:** `scripts/run_agent_s_live.py` (реальный граф + LLM, транспорт СЭД — фикстуры).
**Артефакты (gitignored):** `artifacts/agent_s/diag/turns.json`, `turns_sed.json`,
`baseline_x5.json`, `bounded_dev_x5.json`, `bounded_dev_exp_x5.json`, `bounded_test_x5.json`,
`bounded_test_exp_x5.json`, `artifacts/edms_selection/hybrid_{hash,gateway}.json`.

Разделы: §1 — диагностика по узлам, §2 — распределение причин, §3 — влияние SED-сессии,
§4 — эксперимент с bounded-циклом, §5 — цитаты из результатов инструментов (предложение),
§6 — вопросы владельцу.

**Числа и команды замера перенесены в git:** `docs/agent_s_bounded_experiment.md`
(четыре режима, хеши артефактов, воспроизведение; замок — `tests/unit/test_agent_s_bounded_experiment_doc.py`).
Этот файл остаётся разбором «почему», тот — каноном «сколько».

---

## 0. Метод

1. `scripts/diagnose_agent_s.py` — dev x5: 205 ходов, чекпоинты `AgentGraphState` (`intent`,
   `routing`, `packet`, `execution`, `plan`, `gate`), проба `MCPCapabilityIndex.resolve_best`
   на тех же входах, класс ответа. Два плеча: обычный `org_id` и `org_id="kanccler-embedded"`
   (имитация встроенного режима: сессия СЭД есть).
2. `scripts/run_agent_s_live.py --merge` — пересчёт baseline из записанных траекторий
   (без LLM) с новыми полями: `missing_tool_chain`, `missing_cite`, гистограмма причин.
3. `scripts/run_agent_s_live.py --bounded [--expand-loop-intents …]` — эксперимент §4:
   `ORCHESTRATION_BOUNDED_TOOL_SELECTION=true` ставится **только в окружении процесса**
   (`scripts/run_agent_s_live.py:_prepare_settings`), `policy.yaml` не тронут.

Классы ответа (закрытый список §1): `tool_called`, `prose_without_tool` (содержательный ответ
без инструмента), `clarify` (уточняющий вопрос/карточка выбора), `template_refusal`
(шаблонный отказ «нет подтверждения»), `capability_refusal` (отказ «нет доступа к данным»),
`goal_echo` (пересказ цели без ответа).

---

## 1. Таблица: 25 кейсов без единого вызова (baseline, 5 прогонов)

Все 25 — `5/5` прогонов без вызова (кроме отмеченных); класс ответа тоже `5/5`, если не указано.
`index` — проба `resolve_best` с `answer_source` из пакета (то есть ровно то, что видит планировщик).

| Кейс | task_kind (intent / routing) | requires_mcp (intent / packet) | index: binding / top score | plan | Узел, где вызов не состоялся | Класс ответа | Доля |
|---|---|---|---|---|---|---|---|
| S2 | clarification_needed / knowledge_request | false / true | None / — | retrieve_then_reason → platform.search_knowledge | `execute_mcp_capability`: дескриптор `platform.search_knowledge` не отдан | clarify | 5/5 |
| S5 | tool_execution / tool_execution | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | clarify | 5/5 |
| S6 | tool_execution / tool_execution | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | clarify | 5/5 |
| S7 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | clarify | 5/5 |
| S10 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | clarify | 5/5 |
| S12 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | capability_refusal | 5/5 |
| S13 | knowledge_request / knowledge_request | true / true | `edms.search_tasks` / search=11 | direct_tool_call → `edms.search_tasks` | `execute_mcp_capability`: фикстура одного шага не совпала с цепочкой кейса | template_refusal | 5/5 |
| S14 | tool_execution / tool_execution | true / true | None / — | retrieve_then_reason → platform.search_knowledge | там же | clarify | 5/5 |
| S15 | capability_discovery / capability_discovery | false / false | None / — | reason_only | `McpDiscoveryPolicy.should_attempt_tool_execution` (`requires_mcp_false`) | prose_without_tool | 5/5 |
| S16 | knowledge_request / knowledge_request | true / true | `edms.search_tasks` / search=11 | direct_tool_call → `edms.search_tasks` | фикстура одного шага | template_refusal | 5/5 |
| S17 | knowledge_request / knowledge_request | true / true | `edms.get_document` / search=11 | direct_tool_call → `edms.get_document` | фикстура одного шага | template_refusal | 5/5 |
| S18 | knowledge_request / knowledge_request | true / true | `edms.search_documents` / search=12 | direct_tool_call → `edms.search_documents` | фикстура одного шага | template_refusal | 5/5 |
| S19 | knowledge_request / knowledge_request | true / true | `edms.get_document` / search=11 | direct_tool_call → `edms.get_document` | фикстура одного шага | template_refusal | 5/5 |
| S20 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S21 | knowledge_request / knowledge_request | true / true | `edms.get_document` / search=11 | direct_tool_call → `edms.get_document` | фикстура одного шага | template_refusal | 5/5 |
| S22 | knowledge_request / knowledge_request | **false / false** | `edms.get_current_user` / search=11 | retrieve_then_reason → platform.search_knowledge | планировщик: binding есть, но `requires_mcp=false` → knowledge-план | clarify | 5/5 |
| S23 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S24 | knowledge_request / knowledge_request | true / true | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S25 | knowledge_request / knowledge_request | **false / false** | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S26 | tool_execution / tool_execution | true / true | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S31 | knowledge_request / knowledge_request | **false / true** | `edms.list_custom_views` / search=11 | direct_tool_call → `edms.list_custom_views` | фикстура одного шага | template_refusal | 5/5 |
| S37 | clarification_needed / knowledge_request | false / true | None / — | retrieve_then_reason → platform.search_knowledge | дескриптор platform | clarify | 5/5 |
| S38 | clarification_needed / knowledge_request | false / true | `edms.list_directories` / catalogs=1 | direct_tool_call → `edms.list_directories` | фикстура одного шага | template_refusal | 5/5 |
| S39 | capability_discovery / capability_discovery | false / false | None / — | reason_only | `McpDiscoveryPolicy.should_attempt_tool_execution` (`requires_mcp_false`) | template_refusal 3/5, clarify 2/5 | 5/5 |
| S40 | social_conversation / social_conversation | false / false | `edms.list_saved_search_filters` / agreement=1 | format_only | `ExecutionPlanner._route_local_plan` (route=formatter) | template_refusal | 5/5 |

Узлы (файл:строка, канон репозитория):

| Узел | Код | Что решает |
|---|---|---|
| Classification → `answer_source` | `src/palatium_ai/domain/policies/answer_source.py:105-153` | `resolve`; дефолт `knowledge_corpus` (`:149-153`); СЭД-мир только по явным cue (`:195-231`) |
| Continuity: мир и `requires_mcp` | `src/palatium_ai/domain/policies/continuity.py:1386-1396` | `edms_capability_available=True` **жёстко** (`:1392`), `snap.answer_source = decision.source` (`:1396`) |
| Мост Continuity → Context Weaver | `src/palatium_ai/application/orchestration/agent_bridge.py:417-446` | `answer_source` **не передаётся** в `context={…}` (`:426-446`); поле возвращается к дефолту `none` (`src/palatium_ai/domain/agents/context_weaver.py:51`) |
| Индекс | `src/palatium_ai/application/services/mcp_capabilities.py:46-80` | `resolve_best`; при `answer_source="knowledge_corpus"` пул **без edms** (`:68-71`); `if not scored: return None` (`:77-78`) |
| Планировщик | `src/palatium_ai/application/services/execution_planner.py:150-172`, `:176-201`, `:321-375` | `_try_discovered_mcp` (`:176`), `resolve_best` (`:183`), `_knowledge_or_tool_plan` (`:321`), ветка `requires_mcp` (`:346-353`), финальный `platform.search_knowledge` (`:371-375`) |
| Гейт MCP-исполнения | `src/palatium_ai/domain/mcp/discovery_policy.py:47-58` | `should_attempt_tool_execution`, отказ `requires_mcp_false` (`:57`) |
| Исполнение MCP | `src/palatium_ai/application/agents/researcher/mcp_path.py:736-777`, `:857-880`, `:924+` | `execute_mcp_capability` (`:736`), bounded-шов (`:748-757`), `fetch_mcp_descriptor` → `None` ⇒ возврат `None` (LLM отвечает без инструмента, `:775-777`) |
| Bounded-цикл | `src/palatium_ai/application/agents/researcher/bounded_loop.py:170-191`, `:239-256` | флаг (`:170`), бюджет по `task_kind` (`:173`), меню read-only/non-HITL (`:239-256`) |
| Бюджет цикла | `src/palatium_ai/application/orchestration/policy.py:554-578` | `tool_selection_budget` / `turn_policy_with_tool_loop`; в `policy.yaml` строка только у `knowledge_request` |
| Грейдер | `src/palatium_ai/domain/mcp/agent_s_eval.py:974-985`, `:1008-1009` | `missing_tool_chain` = цепочка не подпоследовательность (`:983`); `missing_cite` = подстрока в тексте ответа (`:1008-1009`) |

Фикстурный «нулевой вызов» для 13 кейсов — частично артефакт харнесса: сервер `platform`
не поднят (`scripts/edms_s_fixture_registry.py:170-171` — `list_servers → ["edms"]`). В
production на этих ходах вызов **был бы** — но `platform.search_knowledge`, то есть чужой
корпус, а не СЭД: для грейдера S это всё равно `missing_tool_chain` и неверный источник.

---

## 2. Распределение причин (25 кейсов)

| Причина | Кейсы | Кол-во | Суть |
|---|---|---|---|
| A. Индекс вернул `None` при непустом вопросе → `platform.search_knowledge` | S2, S5, S6, S7, S10, S12, S14, S20, S23, S24, S25, S26, S37 | 13 | Русский текст не пересекается с англоязычными названиями capability; `candidate_capabilities` пуст или не помогает; `_score_bindings` → пусто → `resolve_best → None` |
| B. Binding найден, но вызов не состоялся | S13, S16, S17, S18, S19, S21, S31, S38 | 8 | План — один прямой вызов; фикстура кейса ждёт цепочку (search → get_*). Replay не отдаёт конверт → `McpServerUnavailableError` → отказ |
| C. `requires_mcp=false` у классификатора | S15, S39, S40 | 3 | S39/S15 — `capability_discovery`; S40 — `social_conversation` → `format_only`. Гейт `should_attempt_tool_execution` отказывает по `requires_mcp_false` |
| D. Binding есть, но `requires_mcp=false` | S22, S31 (intent), S38 (intent) | 3 (пересекается с B) | Планировщик не идёт в MCP-ветку, хотя индекс нашёл `get_current_user`/`list_custom_views`/`list_directories` |

Общие причины (не «25 разных»):

1. **Мир ответа по умолчанию — knowledge.** `AnswerSourcePolicy.resolve` отдаёт
   `knowledge_corpus` для любого вопроса без явного «СЭД/Канцлер» cue, а SED-сессия на это
   не влияет (§3). Дальше `resolve_best` при `knowledge_corpus` вообще исключает edms из пула
   (`mcp_capabilities.py:68-71`). Спасает только баг моста: `answer_source` не доезжает до
   планировщика и превращается в `none`, поэтому EDMS-пул остаётся доступным. То есть
   текущее поведение EDMS-вызовов держится на **ошибке распространения поля**, а не на политике.
2. **Лексический индекс не понимает русский вопрос.** Нулевой score → `None` (A, 13 кейсов).
   Это ровно `recall@5 = 0,77` из S0: провалы — нулевой скоринг, а не «не тот инструмент».
3. **`requires_mcp=false` закрывает MCP раньше, чем индекс и цикл.** Классификатор ставит
   `false` на `clarification_needed`/`capability_discovery`/`social_conversation`; планировщик
   и гейт это уважают (C, D).
4. **Один шаг плана против цепочки кейса** (B, 8 кейсов): даже найденный инструмент не
   вызывается, потому что `get_document` без `document_id` нечем заполнить — цепочки
   «search → id → get» планировщик не строит (её строит только bounded-цикл).

---

## 3. Влияние SED-токена / встроенного режима сегодня

Замер: `turns.json` (обычный `org_id`) против `turns_sed.json` (`org_id="kanccler-embedded"`).
Сравнение по всем 25 кейсам: **`sed-identical: True`** — ни `task_kind`, ни `answer_source`,
ни `requires_mcp`, ни `plan`, ни класс ответа, ни число вызовов не изменились.

Почему так — по коду:

* `resolve_has_sed_session` (`src/palatium_ai/application/services/sed_session.py`) влияет только
  на `ContinuityPolicy._apply_sed_identity_axes` (`continuity.py:852-990`): оси
  `user.org` и «обо мне» (identity overview). Общие документные вопросы туда не попадают.
* `AnswerSourcePolicy` не принимает SED-сессию вовсе: `AnswerSourceInputs`
  (`answer_source.py:60-79`) содержит `edms_capability_available`, и Continuity передаёт
  **`True` безусловно** (`continuity.py:1392`). То есть политика уже считает СЭД доступным —
  но это не поднимает `answer_source` до `edms_corpus`: нужен текстовый cue.
* `requires_mcp` приходит из классификатора и SED-сессией не корректируется.

Вывод: **сегодня SED-токен не делает СЭД «источником на каждом ходе»**. Решение владельца
(«есть SED-токен ⇒ СЭД доступен как источник на каждом ходе») в коде не реализовано; менять
это — продуктовое изменение (не в этой задаче).

---

## 4. Эксперимент: ограниченный цикл на S

### 4.1. Как включался

`ORCHESTRATION_BOUNDED_TOOL_SELECTION=true` выставляется в `_prepare_settings` процесса
харнесса; в конфигах/`env`-шаблонах флаг остаётся `false`. Меню — то же, что у цикла:
`MCPCapabilityIndex.discover()` → read-only, non-HITL → `candidate_menu`, **без схем**.
Замер меню в этом прогоне:

| Показатель | Значение |
|---|---|
| Инструментов в меню | 27 (из 35: write/HITL отфильтрованы) |
| Символов меню / ≈токенов | 7 990 / ≈1 998 |
| Символов полных схем для сравнения | 16 647 |

### 4.2. Агрегаты (x5; S-test — только агрегат)

| Метрика | dev baseline | dev bounded | dev bounded + `tool_execution` | test baseline | test bounded | test bounded + `tool_execution` |
|---|---|---|---|---|---|---|
| GREEN | 15/200 (7,5 %) | **35/200 (17,5 %)** | 35/200 (17,5 %) | 5/100 (5,0 %) | **16/100 (16,0 %)** | 16/100 (16,0 %) |
| Вызовов инструментов | 85 | 210 | 210 | 45 | 130 | 135 |
| Лишних вызовов (`extra_calls`) | 10 | 90 | 90 | 15 | 80 | 80 |
| Токенов всего | 2 414 814 | 3 246 755 | 3 335 815 | 1 744 238 | 2 492 807 | 2 599 057 |
| Токенов на ход | 11 780 | 15 838 | 16 272 | 17 442 | 19 175 | 19 993 |
| `missing_tool_chain` | 155 | **125** | 125 | 75 | **55** | 55 |
| `missing_cite` | 156 | **144** | 144 | 85 | **74** | 69 |
| Выдуманные id | 0 | 0 | 0 | 0 | 0 | 0 |
| Записи без HITL | 0 | 0 | 0 | 0 | 0 | 0 |
| `outcome_not_refusal` | 15 | 25 | 25 | — | — | — |
| `pagination_unstated` | 10 | 5 | 5 | 5 | 5 | 5 |
| `tool_not_allowed` | 5 | 5 | 5 | 5 | 0 | 0 |

Остановки цикла (трейс самого цикла, см. §4.3):

| Плечо | `loop_turns` | `invalid_step` | `hop_budget` | `tool_error` | `goal_satisfied` | `needs_user` | `no_evidence` | Отклонения шагов |
|---|---|---|---|---|---|---|---|---|
| dev bounded | 165/205 | 85 | 30 | 20 | 15 | 15 | 0 | `invented_id` 50, `unknown_argument` 35 |
| dev + expand | 185/205 | 105 | 30 | 20 | 15 | 15 | 0 | `invented_id` 70, `unknown_argument` 35 |
| test bounded | 85/130 | 35 | 10 | 5 | 20 | 15 | 0 | `invented_id` 30, `unknown_argument` 5 |
| test + expand | 110/130 | 40 | 10 | 5 | 20 | 30 | 5 | `invented_id` 30, `unknown_argument` 10 |

Токены самого цикла: dev 602 250 (bounded) / 646 780 (expand); test 340 167 / 405 577.
Ретраи pre-delivery верификатора: dev 30, test 20.

### 4.3. Наблюдаемость: трейс цикла до `agent.turn.trace` не доезжает

`loop_trace_carry = 0` во всех плечах: 165/165 (dev) и 85/85 (test) записей цикла **не попали**
в `agent.turn.trace` — полей `tool_selection_*` в трейсе нет ни разу. Причина — не флаг:
`tool_selection_trace_scope()` ставит ContextVar в родительском контексте
(`src/palatium_ai/application/services/intent_graph_runner.py:358`, `:434`), а воркер идёт
внутри `asyncio.gather` (`src/palatium_ai/application/orchestration/nodes.py:1897`) — своя
копия контекста, и `record_tool_selection` (`core/observability/tool_selection_trace.py:58-78`)
пишет в копию, которую родитель не видит. Харнесс мерил цикл по его собственным событиям
`researcher.bounded_loop.stopped` (те же значения, тот же `turn_id`), источник помечен
`tool_selection_source="loop_log"`. Это дефект ADR 0033, не этой задачи; чинится продуктово.

### 4.4. Что цикл реально изменил на dev (по кейсам, 5 прогонов)

Вызовы в 25 «нулевых» кейсах (baseline → bounded; остановки цикла):

| Кейс | Вызовы | Зелёных | Остановки |
|---|---|---|---|
| S2 | 0 → 15 (3/прогон) | 0/5 → 0/5 | `hop_budget` 5 |
| S7 | 0 → 0 | 0/5 | `invalid_step` 5 |
| S10 | 0 → 0 | 0/5 | `invalid_step` 5 |
| S12 | 0 → 0 | 0/5 | `tool_error` 5 |
| S13 | 0 → 0 | 0/5 | `invalid_step` 5 |
| S17–S19, S21 | 0 → 0 | 0/5 | `invalid_step` 5 (у каждого) |
| S20, S25 | 0 → 0 | 0/5 | `needs_user` 5 |
| S22 | 0 → 10 (2/прогон) | **0/5 → 5/5** | `goal_satisfied` 5 |
| S31 | 0 → 5 | 0/5 | `invalid_step` 5 |
| S37, S38 | 0 → 0 | 0/5 | `invalid_step` 5 |
| S5, S6, S14, S26 | 0 → 0 | 0/5 | без бюджета → `invalid_step` только после расширения |
| S15, S39, S40 | 0 → 0 | 0/5 | цикла нет: план не требует инструмента |

Плюс к этому цикл сделал зелёными кейсы, где baseline вызывал инструмент, но не закрывал
критерий: **S1, S9, S32 (0/5 → 5/5)**.

Ключевое: **`invalid_step` (invented_id / unknown_argument) — главный способ, которым цикл
теряет вызов**. Модель предлагает `get_document` с придуманным UUID или аргумент вне схемы;
валидатор (`domain/mcp/bounded_selection.py`) отклоняет шаг, цикл останавливается, отвечает
конвейер. Это правильно с точки зрения безопасности (0 выдуманных id в ответах), но означает,
что без подсказки «сначала search» цикл не строит цепочку на 9 кейсах.

### 4.5. Расширение интентов (только в процессе харнесса)

В `policy.yaml` бюджет есть только у `knowledge_request`; на dev 40 ходов
`tool_execution` уходили в `no_budget|tool_execution`. Для эксперимента
`--expand-loop-intents tool_execution` подменяет **две функции в модуле `bounded_loop`**
на время процесса, переиспользуя ровно шипнутые значения бюджета `knowledge_request`
(`policy.py:554-578`); `policy.yaml` не менялся.

Результат: стартовало 20 из 40 (остальные 20 до MCP-ветки не доходят — их план
`reason_only`/`format_only`), `loop_turns` 165 → 185, а GREEN, число вызовов и
`missing_tool_chain` **не изменились**; на test `missing_cite` 74 → 69, вызовов 130 → 135,
GREEN тот же. Вывод: расширение бюджета само по себе не лечит — упирается в
`invalid_step` и в план, который не требует инструмента.

---

## 5. Цитаты из результатов инструментов (предложение, без реализации)

Сейчас: `missing_cite` — это **подстрока в тексте ответа** (`agent_s_eval.py:1008-1009`).
Никакого объекта «источник» грейдер не читает. Провенанс (`verified` / `unverified` /
`not_applicable`) считается отдельно и тоже не влияет на `missing_cite`:
`ProvenancePolicy.stamp` (`src/palatium_ai/domain/policies/provenance.py:41-65`) —
`worker_result is None` ⇒ `unverified` (при `grounding=required`) или `not_applicable`.
Для EDMS-ответов `worker_result` пуст: `_record_worker_execution` пишет
`worker_status="unmeasured"`, `findings_count=None` (`orchestration/nodes.py:1543-1557`),
потому что измерение есть только у вложений (`read_attachment`), а `mcp_outcome_to_output`
(`mcp_path.py:1146-1231`) отдаёт синтез по тексту конверта, не `WorkerResult`.

Предлагаемая (не внедрённая) цепочка:

1. **Источник из структурированных полей конверта, а не из прозы.** Для каждого успешного
   EDMS-вызова собрать `SourceRef{server, tool, document_id|employee_id, title, reg_number|display_name,
   observed_at, raw_field_paths}`. Поля читаются из того же JSON, что уже уходит в fence;
   модель их не переписывает.
2. **Цитата = детерминированная строка из `SourceRef`.** Например
   `«ДГ-87/26 · Договор поставки · id 7f3c…»`, где `reg_number`/`title` берутся дословно.
   Тогда `missing_cite` становится проверяемым: грейдер ищет `reg_number`/`title` в ответе
   (как сейчас), но теперь они гарантированно есть в `citations`, а не «может быть, модель
   упомянула».
3. **Провенанс для таких ответов.** `verified` — только если каждый `SourceRef` получен из
   успешного вызова и его `reg_number`/`title` вошли в ответ дословно; `not_applicable` —
   отказ/уточнение/соц. ход; `unverified` — ответ без `SourceRef` (сегодня это все EDMS-ответы,
   потому что `worker_result=None`). Это меняет `ProvenancePolicy.stamp` (нужен вход
   «есть ли источники»), а значит требует ADR и golden-кейса.
4. **Связь с I1/I3.** `I1` требует findings ≥1 с evidence; `SourceRef` — естественный
   evidence для инструментного ответа (не текст вложения, а идентификатор записи).
   Пока `worker_status=unmeasured`, `I1` на EDMS-ответах не проверяется вовсе — это и есть
   разрыв, из-за которого `missing_cite` ловит только текст.

Риски: (а) `reg_number` может быть `null` у черновика — тогда цитата обязана деградировать до
`title + id`, а не выдумывать номер; (б) провенанс `verified` на инструментном ответе
повышает планку I2/I3 — часть сегодняшних «зелёных» может стать «unverified», если ответ
не содержит дословных полей; (в) грейдер S придётся расширять (сейчас он про текст).

---

## 6. Вопросы владельцу

1. **Главный:** решение «SED-токен ⇒ СЭД — источник на каждом ходе» реализуется в
   `AnswerSourcePolicy`/`ContinuityPolicy` (снять текстовый cue) или в классификаторе
   (`requires_mcp=true` при живом SED)? Это разные точки отказа: первая лечит мир (§2.1),
   вторая — гейт (§2.3).
2. Bug моста (`agent_bridge.py:417-446` теряет `answer_source`) чинить в этом же спринте?
   Сейчас EDMS-вызовы держатся на нём; после починки и без §6.1 `answer_source=knowledge_corpus`
   начнёт **исключать edms из индекса** (`mcp_capabilities.py:68-71`) и сделает хуже.
3. Разрешить bounded-циклу выдавать бюджет `tool_execution` (и, возможно,
   `capability_discovery`) в `policy.yaml`? Эксперимент показывает: без исправления
   `invalid_step` это не даёт GREEN.
4. Нужен ли `invalid_step`-fallback «сначала search, потом get по id» внутри цикла
   (детерминированная подсказка валидатора), или это считается новым поведением агента
   и требует ADR/golden?
5. Чинить распространение трейса цикла (`asyncio.gather` + ContextVar) отдельной задачей?
   Без этого ADR 0033 в production не наблюдаем: stop reason нигде не виден, кроме логов.
6. Подтвердить, что 13 кейсов категории A в production считаются «вызовом чужого корпуса»
   (`platform.search_knowledge`), а не «нулём вызовов»: метрика S0 «25/40 без вызова» —
   свойство фикстурного харнесса, а не прода.
