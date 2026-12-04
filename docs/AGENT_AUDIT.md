# AGENT_AUDIT — оркестрация чата vs целевой агентный цикл

**Дата:** 2026-12-04  
**Фаза:** 0 (только аудит, без правок кода)  
**Сценарии-мотиваторы:** (1) «обращайся по имени» / «мое»; (2) реквизиты договора → «прочитано 5 из 87» → «продолжай» с дрейфом темы.

**Вердикт гипотезы:** подтверждена. Hot path — фиксированный LangGraph-конвейер (Intent → … → Worker → Critic → Formatter) с детерминированными роутерами, шаблонными отказами и ограниченным observation-loop (≤2 tool hops). Цикла «модель сама выбирает tools до критерия готовности» нет. Отдельного `task state` (`user_goal` / `pending_question` / `covered_sources`) нет.

---

## 1. Оркестрация чата

### Топология

Закрытый LangGraph `StateGraph`, не ReAct/tool-use loop модели:

| Этап | Файл | Строки |
|------|------|--------|
| Builder / рёбра | `src/palatium_ai/application/orchestration/graph.py` | 1–11 (докстринг), 50–68 (`build_agent_graph`), 93–149 (`_wire_agent_edges`) |
| Entry | `IntentService` | `src/palatium_ai/application/services/intent_service.py` ~105–109, `classify` / `process_stream` |
| Runner | `IntentGraphRunner.run_graph` | `src/palatium_ai/application/services/intent_graph_runner.py` ~296+ |
| ADR | `docs/adr/0009-langgraph-supervisor-workers.md` | 9–37 (явно отвергает «один агент с tools») |

Поток:  
`START → IntentClassifier → (MemoryMutation | IdentityReply | AttachmentSelection | Contextualizer) → Supervisor → Weaver → Worker(s) → Critic ⇄ quality_revision → Formatter → END`.

### Кто выбирает инструмент — код, не модель

1. **IntentClassifier (LLM)** ставит оси (`task_kind`, `grounding`, `memory_mutation`, `identity_ask_axis`, …) — `application/agents/intent_classifier/prompts.py`.
2. **Supervisor** маршрутизирует по **матрице кода**, не по tool_calls модели:  
   `application/agents/supervisor/routing.py` `ROUTE_MATRIX` 27–32, `_DEFAULT_PLANS` 14–23.
3. **ExecutionPlanner** (код) выбирает strategy / MCP binding:  
   `application/services/execution_planner.py` 39–72, discovery через `MCPCapabilityIndex.resolve_best`.
4. **Capability index** — лексический скоринг токенов запроса vs tool tags (+ EDMS lexicon), не LLM tool choice:  
   `application/services/mcp_capabilities.py` 46–80, 175–206.
5. **Researcher MCP path** вызывает **один** (иногда +1 hop) заранее выбранный tool:  
   `application/agents/researcher/mcp_path.py` `execute_mcp_capability` 708–815, `resolve_mcp_tool_binding` 818–853.
6. Observation loop жёстко ограничен:  
   `domain/policies/researcher_observation.py` `MAX_TOOL_HOPS = 2` (стр. 16–17), `MAX_EVIDENCE_SYNTHESIS_PASSES = 2` (34–36).

Условные рёбра после Intent / Worker — чистые роутеры по state-флагам (`route_after_intent`, `route_after_worker` → `honest_refusal` без Critic):  
`orchestration/nodes.py` 1219+, 3047–3074.

**Итог п.1:** цикл «модель → tool_calls → результаты → модель» **отсутствует**. Есть конвейер с LLM-узлами и **кодовым** выбором tool/ветки. ADR 0009 это фиксирует как осознанное решение.

---

## 2. Тексты отказов («нет дословного…», «прочитано X из Y»)

### Источник — шаблоны в каталоге, не свободный текст модели

| Ключ | RU текст | Файл |
|------|----------|------|
| `grounding_required_no_evidence` | «В прочитанном источнике нет дословного подтверждения… пересказывать… не буду» | `src/palatium_ai/locales/ru.ftl` **25** |
| `coverage_read_units` | «Прочитано: {read} из {total} фрагментов.» | `ru.ftl` **29** |
| `coverage_evidence` | «Пунктов с дословным подтверждением: …» | `ru.ftl` **33** |
| `grounded_summary_body` | «Подтверждённых пунктов: {findings}.» | `ru.ftl` **79** |
| `budget_exhausted_honest_exit` | лимит вызовов | `ru.ftl` **37** |

Рендер строк покрытия:  
`application/agents/formatter/coverage_lines.py` 32–62.  
Вставка в grounded / honest-exit:  
`formatter/grounded_render.py` 235–238; `orchestration/writer.py` 279–316.

### Условия включения

1. Worker измерил `WorkerResult`; при `grounding=required` и отсутствии verbatim-findings disposition = `honest_refusal` → `refusal_reason = grounding_required_no_evidence`  
   (`orchestration/nodes.py` 1650–1663; `selectors.decide_after_worker`).
2. `route_after_worker` при непустом `refusal_reason` ведёт сразу в Formatter (минуя Critic):  
   `nodes.py` 3064–3068.
3. Formatter / grounded path рисует FTL-копию + coverage lines; политика решения —  
   `domain/policies/grounded_answer.py` `decide` 81–158 (`refusal` / `partial` / `grounded`).
4. I3: цитаты без дословного совпадения выкидываются (`evidence_verifier.py`); потеря всех findings → `no_evidence`.

**Связь со сценарием 2:** отказ «нет дословного подтверждения» + «Прочитано: 5 из 87 фрагментов» — **детерминированный** путь I1/I2/I3 + coverage metric, не «модель решила честно отказать». Остановка по шаблону/измерению, не по исчерпанию поиска реквизитов.

---

## 3. Чтение документа (5 из 87)

### Что такое «фрагменты»

`Coverage.units_*` — **абзацы/предложения источника**, чья нормализованная форма встретилась в ответе:

```122:146:src/palatium_ai/application/services/evidence_measure.py
def coverage_from_answer(...):
    ...
    units_read = sum(1 for paragraph in paragraphs if normalize_for_match(paragraph) in normalized_answer)
```

«5 из 87» = 5 единиц попали в ответ из 87 единиц документа — **метрика покрытия ответа**, не «прочитано ровно 5 чанков с диска».

### Чем реально ограничено чтение

| Механизм | Лимит | Где |
|----------|-------|-----|
| Бюджет тела `read_attachment` | 12 000 символов | `researcher/config.py` 85–88 |
| Map-reduce чанки | `CHUNKED_SYNTHESIS_MAX_CHUNKS = 8` | `config.py` 88; `document_synthesis.py` 34–80 |
| Tool hops / evidence repair | max 2 | `researcher_observation.py` 16–36 |
| Expand / degraded lines | ask-ranked, `limit` 12 / degraded 8 / focused 3 | `expand_answer.py` 329–331, 477–540 |
| Turn LLM budget (knowledge) | 4 calls (expand overlay 6) | `orchestration/policy.yaml` 114–124, 156–159 |

`DocumentSynthesisPolicy.plan` режет **последовательно с начала** (contiguous slices), без ранжирования по вопросу «реквизиты» / секциям договора (`document_synthesis.py` 49–80). Ask-ranking есть только в `ExpandAnswerPolicy.select_lines` (expand/degraded), не как универсальный «агентный поиск по документу до покрытия чек-листа».

### «Читать дальше»

- Отдельного `covered_sources` / курсора «прочитано до offset N, продолжить» **нет** (поиск по репо: `user_goal` / `covered_sources` / `pending_question` / `task_state` — пусто).
- «продолжай» → Continuity remount expand over file (`continuity.py` 441–455, 1719–1741), без обязательства продолжить **исходный** чек-лист реквизитов.
- Повторный hop — только truncation / EDMS hydrate / evidence repair (≤2), не «ещё не нашли стороны/цену».

---

## 4. Короткие реплики («продолжай», «да», «мое»)

### Что есть вместо task state

| Механизм | Назначение | Где |
|----------|------------|-----|
| `TurnState` | active document, requirements, pending HITL/file choice, `address_formality` | `domain/turn/state.py` 48–77 |
| Continuity + Contextualizer | rewrite / continuation_kind / prior excerpt | `domain/policies/continuity.py` |
| `SlotAnswerPolicy` | короткий ответ на **наш** вопрос про профиль | `domain/policies/slot_answer.py` |
| Scratchpad pins | краткоживущие asks/preferences в треде | `orchestration/selectors.py` 167–204 |

**Нет:** `user_goal`, `subgoals[]`, `pending_question` (общее), `known_facts` задачи, `covered_sources`, `last_tool_results` как переживает суммаризацию состояние задачи.

### Поведение по сценариям

- **«продолжай»:** regex/множество форм (`_CONTINUE_ASK_FORMS`, `is_explicit_continue_ask` — `continuity.py` 117–123, 441–455). Remount expand / recover false `new_topic`. Исходная цель («реквизиты») **не** хранится отдельно → дрейф к теме последнего assistant excerpt (форс-мажор и т.п.) объясним.
- **«да»:** ack гипотезы имени (`_NAME_CONFIRM_ACKS`, `_confirm_name_hypothesis` — `slot_answer.py` 113–134; `intent_graph_runner.py` 1029–1067). Не общий «да = ответ на pending_question задачи».
- **«мое»:** слово в `_CLAUSE_STARTERS` (`slot_answer.py` **237–238**) → `nominal_value` возвращает `None` (427–432) → **не** пишется в `preferred_name`. Реплика уходит дальше как обычный turn без привязки к «используй firstName из me».

Диалоговое окно: последние **12** turns (`intent_graph_runner.py` `_DEFAULT_DIALOG_WINDOW = 12`, ~78; researcher history clip 6 000 chars — `mcp_path.py` ~1649).

---

## 5. Системный промпт / контекст

### Пользователь

- SED `/me` парсится в **структуру** `SedMeIdentity` (`first_name`, `last_name`, `middle_name`, `display_name`):  
  `presentation/security/sed_identity.py` 15–25, 85–104.  
  `display_name` = `LastName F.M.` (`create_full_name_with_initial` 70–82).
- В память профиля сидится **одна строка** `user.preferred_name` = `display_name` (ФИО-инициалы), **не** отдельные first/middle/last:  
  `application/services/sed_profile_seed.py` 30–54.
- В промпт Formatter: блок **KNOWN FACTS** из `ProfileFact.text` (строки), не JSON полей firstName:  
  `nodes.py` 2122–2158; `formatter/parsing.py` `build_formatter_prompt_parts` 592–625; промпт `formatter/prompts.py` ~247+.
- `ADDRESS FORMALITY` (ты/вы) из `TurnState` — отдельно от имени (`turn/state.py` 74–77).

### История / tools / лимиты

- История: `DialogTurnWindow` (12 turns) + char/token caps (`limit_history_messages`, Formatter dialog max tokens).
- Результаты tools: fenced summary (`summarize_mcp_content`), бюджет envelope / 12k для attachment; не «выжимка + id с перечитыванием по запросу агента».
- Полной conversational summarization как отдельного durable summary слоя (поверх окна) в hot path нет; sleep-time `memory_extract` берёт limit=8 (`memory_extract.py` ~386).

---

## 6. Долговременная память профиля

| Слот | Назначение |
|------|------------|
| `user.preferred_name` | имя для обращения |
| `user.locale` / `user.org` / `user.location` | прочие UX-слоты |

- SoT: `memory.entries` → `ProfileProjection` (`domain/memory/profile_facts.py` 1–55).
- Запись: HITL / `put_profile_slot` / pre-graph captures (`intent_graph_runner.py` 880–948); Intent `memory_mutation=save` с `memory_key` вроде `addressing_preference` (classifier prompts ~394–397).
- Owner = `user_id` из сессии/JWT (seed через exchange), не клиентский SedContext для ACL.
- **Дыра сценария 1:** seed кладёт фамилию-форму; предпочтение «по имени» не мапит на `firstName`; «мое» не резолвится в firstName; уточняющий вопрос не обязан сверяться с уже известным firstName в me.

---

## 7. Evals / трейсинг / лимиты шагов

### Evals

| Слой | Где |
|------|-----|
| Agent evals PR | `docs/agent-evals.md`; `application/agents/*/evals/` |
| EDMS tool chains E1–E52 | `docs/integration/edms/EVAL_SET.md`; `domain/mcp/edms_eval_cases.py` |
| Product quality W9 | ADR-0012; `evals/product_quality/` |
| Voice / conversation hold | `tests/eval/`, `evals/baselines/` |

**N1–N7 (траектория агента: имя, реквизиты, continue, drift) в EVAL_SET отсутствуют** — только EDMS tool-order / HITL классы.

### Трейсинг

- OTel-primary + structlog: `core/observability/tracing.py` (`traceable`, GenAI attrs).
- Per-turn `trace_id`: `intent_graph_runner.py` ~622–631, 814.
- Метрики hops / grounding / handoffs: `core/observability/metrics.py`, ADR 0009/0011.
- **LangSmith** как продукт-дашборд траекторий в коде не найден (OTel/structlog/свои counters).

### Лимиты

- Turn: `policy.yaml` `max_llm_calls` / `latency_budget_ms` / `budget_exhausted_writer` (см. §3 таблицу).
- Critic revisions: `budgets.max_revisions: 1` (`policy.yaml` 166).
- Researcher: `MAX_TOOL_HOPS=2`.
- При исчерпании — FTL honest_exit / deterministic cards (`writer.py`), не «продолжи поиск реквизитов».

---

## 8. Жёстко закодированные шаблоны / ветви (отвечают вместо модели)

Неполный, но операционный список (то, что подменяет или обрезает свободный ответ модели):

1. **LangGraph topology + `route_after_*`** — `orchestration/graph.py`, `nodes.py`.
2. **Supervisor `ROUTE_MATRIX` / `_DEFAULT_PLANS`** — `supervisor/routing.py` 14–32.
3. **ExecutionPlanner strategies** (file reread, prior-grounded skip, MCP unresolved, attachment grounded) — `execution_planner.py`.
4. **MCPCapabilityIndex lexical binding + `edms_lexicon`** — `mcp_capabilities.py`, `domain/mcp/edms_lexicon.py`.
5. **FTL refusals / coverage / budget_exhausted / capability cards** — `locales/ru.ftl` 25–81; `writer.py`; `coverage_lines.py`.
6. **Grounded projection (ADR-0014)** — `grounded_render.py` + `GroundedAnswerPolicy` (без LLM).
7. **Identity fast path** — `identity_reply` node → END (`graph.py` 110–111; `identity_reply.py`).
8. **Memory mutation HITL card** без prose «запомнил» — `memory_mutation_node`.
9. **SlotAnswer / bare-name / name hypothesis** pre-graph — `intent_graph_runner.py` 880–1111; `slot_answer.py`.
10. **Continuity continue/expand regex recoveries** — `continuity.py` (`is_explicit_continue_ask`, `_recover_continue_ask_after_false_new_topic`).
11. **Verbatim seal / format_only passthrough** — `formatter/parsing.py` `seals_verbatim_body`.
12. **Degraded expand markers** («Углубление недоступно…») — `expand_answer.py` 353+.
13. **AnswerSource / FileReference policies** (мир ответа до tools) — ADR 0032; политики Continuity/Planner.
14. **I2 short-circuit** worker → Formatter on `refusal_reason` — `nodes.py` 3047–3068.
15. **Repeat suppression / meta_answer / presentation ownership** — соответствующие `domain/policies/*`.

---

## Связь с двумя прод-сценариями

### Сценарий 1 (имя)

| Наблюдение | Причина в коде |
|------------|----------------|
| Лишний вопрос «какое имя» | Addressing → social/generation; нет политики «есть firstName → применить без уточнения» |
| «мое» → фамилия | `мое` отвергается SlotAnswer; seed/`preferred_name` = `LastName F.M.` |
| firstName был в me | Парсится в `SedMeIdentity`, **не** попадает в KNOWN FACTS как отдельное поле |
| Предпочтение не сохранено | Нет надёжной записи «address by firstName» + «мое» не резолвится |

### Сценарий 2 (реквизиты / продолжай)

| Наблюдение | Причина в коде |
|------------|----------------|
| Отказ «нет дословного…» | FTL `grounding_required_no_evidence` + I2 |
| «5 из 87» | Coverage metric, не «агент просмотрел 5/87 и остановился осознанно» |
| Не дочитал / не искал реквизиты | Нет query-driven iterative read; лимиты 12k/8 chunks/2 hops; нет чек-листа реквизитов |
| «продолжай» → форс-мажор | Нет `user_goal`; continue = remount expand от prior prose |
| Разный формат цитат | Cite / plain / bullet в expand + grounded `[n]` + worker prose — несколько путей |

---

## Адаптация целевой архитектуры (A–H) по фактам

| Цель | Факт сейчас | Следствие для плана |
|------|-------------|---------------------|
| **A** единый agent loop | Конвейер + ADR 0009 против «один агент с tools» | P6 не «выкорчевать граф за один PR»; ослаблять кодовый tool-routing внутри Researcher/Weaver, сохраняя Host pins / HITL / I1–I2. Полный ReAct — отдельное ADR-решение после evals. |
| **B** task state | Только `TurnState` (файл/HITL/formality) | P2: новый слой рядом с `TurnState`/checkpointer, не подмена TurnState |
| **C** контекст | preferred_name строкой; me-структура теряется | P3: structured UX fields + политика уточнений |
| **D** verifier | Critic + Constitution + grounded gates; **нет** goal/topic verifier | P5: verifier по `user_goal` / тематике поверх существующего Critic |
| **E** агентное чтение | map-reduce с начала + expand ask-rank | P4: query/section retrieval + covered_sources; не только поднять N |
| **F** память предпочтений | слоты есть; seed = ФИО-инициалы; «мое» сломан | P3: firstName-aware addressing + трактовка possessives |
| **G** tools | set B / pins / lexical bind | Не расширять set B; улучшить descriptions + agentic chain внутри hop budget |
| **H** observability | OTel/metrics есть; нет trajectory dashboard N1–N7 | P7 + P1 evals |

---

## Рекомендуемый порядок PR (без изменений в этой фазе)

| PR | Содержание | Ожидание evals |
|----|------------|----------------|
| **P1** | Этот аудит + EVAL_SET **N1–N7** (trajectory graders) на текущем коде | **RED** baseline |
| **P2** | Task state + интерпретация коротких реплик относительно цели | N2, N4, N7 → зеленеют первыми |
| **P3** | Профиль: structured name fields; политика уточнений; фикс «мое»/firstName | N1, N2 |
| **P4** | Агентное чтение документа + grounding + единый `[n]` | N3, N5 |
| **P5** | Goal/topic verifier + stop criteria + human-readable budget stop | N3–N5, метрики остановок |
| **P6** | Ослабление lexical/regex routers и FTL-отказов «пересказывать не буду»; укоротить system prompts | Регрессия E1–E52 + N* |
| **P7** | Trajectory tracing / дашборд метрик (без секретов) | Наблюдаемость |

Ограничения из ТЗ сохраняются: set B EDMS tools, Host pins, HITL/ToolPolicy, I1/I1.1/I2a, JavaEdms не трогать, **не коммитить** в этой фазе.

---

## Файлы-якоря (быстрый указатель)

```
orchestration/graph.py          — топология
orchestration/nodes.py          — route_after_*, refusal → Formatter
orchestration/writer.py         — budget / honest_exit templates
orchestration/policy.yaml       — лимиты LLM на ход
agents/researcher/mcp_path.py   — tool bind + ≤2 hops
domain/policies/researcher_observation.py — MAX_TOOL_HOPS
domain/policies/grounded_answer.py / formatter/grounded_render.py — отказ/проекция
locales/ru.ftl:25,29            — тексты прод-отказа
domain/policies/continuity.py   — «продолжай»
domain/policies/slot_answer.py  — «мое» отвергается
services/sed_profile_seed.py    — seed ФИО-инициалов
domain/turn/state.py            — TurnState ≠ task state
docs/integration/edms/EVAL_SET.md — E1–E52 без N1–N7
```

**Фаза 0 завершена. Дальше — только по плану P1+ (отдельные PR), после явного старта следующей фазы.**
