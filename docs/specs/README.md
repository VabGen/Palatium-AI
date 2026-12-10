# Спецификации продукта (SPEC)

Норма — [`.cursor/rules/005-spec-driven-development.mdc`](../../.cursor/rules/005-spec-driven-development.mdc):
спека фиксирует **намерение и решения**, норму (правила `NNN-*.mdc`) не пересказывает.
Исполняемый закон — [`000-answer-constitution.mdc`](../../.cursor/rules/000-answer-constitution.mdc) (I1–I13).

Один PR = одна спека. Расширение scope внутри PR — нарушение (005).

Метрики. Изменение поведения агента требует golden-кейса и строки в [`../slo.md`](../slo.md)
(порядок изменения — в самом файле). Спека, которая вводит метрику, ссылается на её ID
`SLO-B*`; метрику без записи в `slo.md` считать несуществующей.

Открытые вопросы. Каждый пункт §«Открытые вопросы» закрывается строкой
`**решено (Wave 0, 2026-11-18): …**` с обоснованием и альтернативой, либо остаётся открытым
с указанием, кто и когда решает. Открытый вопрос не блокирует спеку, но блокирует PR,
который от него зависит.

## Индекс

| Spec | Инварианты | Волна | Зависит от | Контракт |
|---|---|---|---|---|
| [SPEC-001](SPEC-001.md) Evidence & WorkerResult | I1, I2, I3 | P0-1 | — | `domain/agents/evidence.py`, `orchestration/nodes.py` |
| [SPEC-002](SPEC-002.md) TurnState & Resolver | I6 | P0-2 | — | `domain/turn/state.py`, `services/attachment_reference_resolver.py` |
| [SPEC-003](SPEC-003.md) Roles & Context | I4, I5 | P0-3 | 002 | `domain/dialog/messages.py`, `domain/dialog/history.py`, `services/context_builder.py` |
| [SPEC-004](SPEC-004.md) Policy & Routing | I2, I11 (+I10 шов) | P0-4 | 001, 002 | `orchestration/policy.yaml`, `orchestration/policy.py`, `domain/policies/critic_verdict.py`; adoption таблицы селекторами, fast-path `identity_question` (Wave 22), единица `max_llm_calls` = все вызовы хода и baseline 18 ходов (Wave 23) |
| [SPEC-005](SPEC-005.md) Profile Facts | I8 | P0-5 | 003, 004 | `domain/memory/profile_facts.py`, `domain/memory/known_facts.py`, `memory_recall.py` |
| [SPEC-006](SPEC-006.md) Observability | поддержка всех | P0-6 (параллельно) | — | `agents/harness.py`, `docker-compose.yml` |
| [SPEC-007](SPEC-007.md) Turn Budget Guard | I13 (+I1/I2/I7/I11) | P0-7 | 004 | `domain/policies/turn_budget.py`, `services/turn_budget_guard.py`, `agents/harness.py`, `orchestration/nodes.py`, `writer.py`, `policy.yaml → budgets.enforcement` |
| [SPEC-008](SPEC-008.md) Answer Source Routing | I2, I4, I6, I8, I11 | Alive W0–W5 | 002, 004; ADR 0032 | `domain/types/axes.py` (`AnswerSource`), `domain/policies/answer_source.py`; Continuity/Planner W2–W3 |
| [SPEC-009](SPEC-009-task-class.md) Task Class (что человек просит) | C1, C2, C3 (P9); I2, I11 | P9-6.1 | 004, 008 | `domain/types/axes.py` (`TaskClass`), `domain/policies/task_class.py`, `intent_classifier/{schema,prompts,parsing}.py`, `agent_p9/task_class_dataset.py` |

Каталог системного текста (не спека): [`i18n.md`](i18n.md) — Fluent-каталог гарантий,
fallback по скрипту, регистр из `TurnState`, паритет-гейт и офлайн-перевод с маркером
`# needs-review` (ADR 0020, Slice 3).

Аудит закона (не спека): [`ratification-audit-2026-11-19.md`](ratification-audit-2026-11-19.md) —
мутационная проверка I1–I12 (каждый guard гасился, модуль инварианта обязан покраснеть).
Итог: 12/12 ловят свою мутацию; два модуля усилены (I6 — сигнатура `decide_rehydrate`,
I11 — отрицательный кейс `validate_policy`), с ратификации не снят никто. Новый инвариант
ратифицируется только вместе с тестом, который краснеет при отключённом guard'е.

Долг записи состояния (не спека): [`DEBT-session-state-cas.md`](DEBT-session-state-cas.md) —
все пути записи `sessions.context`, единственный DB-писатель под advisory-замком треда.
R1 **закрыт 2026-11-20**: CAS версии `TurnState` выполняется в транзакции под тем же
кросс-процессным `pg_advisory_xact_lock` (доказательство —
`tests/integration/test_turn_state_cas_concurrency.py`), владелец и дата в документе.

## Карта тиров — где она реально живёт

Черновик спеки утверждал, что отображение `fast → tier-small`, `standard → tier-mid`,
`frontier → tier-frontier` задаётся в `core/types/model_registry.py`. В `dev` это не так,
и дублировать карту нельзя (050). Фактическое распределение ответственности:

| Что | Где | Значения |
|---|---|---|
| Абстрактный тир агента | `core/types/model_registry.py` → `AbstractModelTier` | `frontier` / `standard` / `fast` |
| Runtime-тир (то, что стоит в `AgentConfig.model_tier`) | там же → `RuntimeModelTier` | `nano` / `small` / `mid` / `frontier` / `deep_reasoning` |
| Мост runtime → abstract | `abstract_tier_for()` в том же файле | `mid → standard`, `deep_reasoning → frontier`, … |
| Привязка тира к провайдеру/модели | `Settings.llm.resolve_tier_binding()` (`infrastructure/llm/factory.py`) | конфиг шлюза |
| Псевдо-цены алиасов шлюза | `core/finops/pricing.py` | `openai/tier-small` / `tier-mid` / `tier-frontier` |

`policy.yaml` (SPEC-004) использует **абстрактный** тир (`frontier|standard|fast`);
перевод в runtime-тир и в алиас шлюза — только через `model_registry` и
`resolve_tier_binding`. Литералы `tier-*` и `mid/nano` в агентах и спеках не повторяются.

## Статус

- `SPEC-001` — **контракт, I3 и измерение синтеза реализованы** (2026-11-18):
  `domain/agents/evidence.py`, `services/evidence_verifier.py` (`verify_quotes`), продюсер
  `services/evidence_measure.py` (цитаты берутся из текста, а не из самоотчёта LLM) и
  `palatium_worker_evidence_total{outcome}`; `findings[{claim,quote}]` добавлены в контракт
  researcher, так что синтез по документу даёт проверяемые цитаты (SPEC-001 §5); `I1` и `I3`
  ратифицированы; поведенческий гейт — `tests/golden/test_no_false_refusal.py`.
- I2 закрыт швом `selectors.decide_after_worker` (2026-11-18): измеренный `WorkerResult` под
  `grounding="required"` без findings уводится ребром `route_after_worker` в детерминированный
  отказ, а не в прозу; стриминг черновика подавлен. Кейс-закон —
  `tests/golden/test_grounded_answer_or_refusal.py`.
- `SPEC-003` — **окно диалога переведено на типизированные реплики** (2026-11-19, Wave 10):
  `domain/dialog/history.py` — `history_messages` (роль выводится из реплики, `<<<…>>>` не
  создаёт сообщение, коррекции применяет `DialogCorrectionPolicy`) и `render_history_block`
  (при лимите только целые реплики; не поместившаяся самая новая — пометка с измеренной
  длиной, не обрезка). Подключено в трёх реальных сборщиках: `_load_key("history")`,
  `harness._flatten_dialog_window_json`, `memory_extract.build_extract_excerpt` (вместо
  `as_prompt_block()[:12000]`); там же имена вложений теперь читаются по ключу писателя
  (`attachment_names`).
  **Приёмник и первый агент (Wave 11):** `PromptAssemblyParts.dialog_messages` — история идёт
  `ChatMessage` с реальной ролью (взаимоисключающе с `dialog_block`); researcher
  (`llm_research`, `mcp_path._synthesis_messages`) передаёт `history_messages` вместо строки.
  **Сборщик хода (Wave 12):** `build_messages` (`context_builder`) — порядок persona →
  KNOWN FACTS → PROFILE (UNCONFIRMED) → ACTIVE DOCUMENT → compaction → история →
  tool_results → user; блок документа
  хода — `domain/turn/document_block.py` (только идентификаторы, без выдуманных имён), новый
  `Origin="turn_state"`; бюджет закрывается заглушками tool-результатов и выбросом целых ходов,
  неразрешимое переполнение — `ValueError`. Тесты `tests/contract/test_build_messages.py` +
  сборка в ратифицированных `test_i4_*`/`test_i5_*`. Живого потребителя пока нет: adoption
  в ходе — изменение поведения агента, нужен golden-кейс и строка в `docs/slo.md`.
  **Санация (Wave 13):** `domain/policies/history_sanitation.py` (реестр точных строк, а не
  шаблонов; `service_marker` — структурный `<<<…>>>`), `services/history_sanitation.py`
  (план → dry-run отчёт → адресное удаление), `infrastructure/memory/sanitation_backup.py`
  (снимок всего треда в `artifacts/history-backup/` **до** первого `DELETE`) и
  `scripts/clean_thread_history.py` (+ `scripts/history_sanitation_registry.json`).
  Единицы удаления: `pair` (фикстура = вопрос + следующий ответ, иначе I5), `line`
  (факт-как-реплика), `block` (маркер). Есть `--report-candidates` (обнаружение без удаления),
  `--all-threads` с keyset-курсором и `--resume-cursor`, `--restore-drill` и авто-откат из
  снимка при нарушении I4/I5.
  Golden: `tests/golden/test_history_sanitation.py`.
  **Writer прямого ответа (Wave 14):** formatter получает историю живыми репликами
  (`build_formatter_dialog_messages` → `PromptAssemblyParts.dialog_messages`), а не полем
  `dialog_history` внутри `<formatter_input>`; лимит применяется к целым репликам
  (`limit_history_messages`), посимвольная обрезка удалена вместе с константой. §9 DoD
  закрыт golden-кейсом `tests/golden/test_turn_message_assembly.py` (4 типа ролей, 0 `<<<`,
  0 тестовых промптов, нет обрезки «…»).
  **Контекст хода (Wave 15):** `services/turn_context.py::TurnContext` — один владелец порядка
  блоков и ролей с двумя выходами (`to_prompt_assembly` = `build_messages` для контракта/golden,
  `to_prompt_parts` для wire). `PromptAssemblyParts.known_facts_block`/`profile_inferred_block`/
  `turn_state_block` вставляются в context-тир (D4b: подтверждённые и выведенные факты — два
  разных блока); formatter собирает промпт через `build_formatter_prompt_parts`.
  Живые источники: `load_profile` в `formatter_node` (один детерминированный `list_entries` на
  ход) и канал `AgentGraphState.turn_state`, который `IntentGraphRunner` проецирует из строки
  сессии (`project_turn_state`). Тесты: `tests/contract/test_turn_context.py` (7),
  `tests/unit/test_formatter_turn_context_wiring.py` (4), golden +3.
  Осталось: adoption `build_messages` в живом ходе целиком (запись `TurnState` в конце вместе с
  резолвером, SPEC-002 §12 п.3); затем прогон санации на проде и только после него — строгий
  валидатор на чтении (§11 Q2).
  **Последний агент на репликах (Wave 21):** `Contextualizer` больше не кладёт историю строкой
  (`dialog_history` удалён из пейлоада) — реплики идут в `PromptAssemblyParts.dialog_messages`
  (`history_messages` + `limit_history_messages`), подсказки памяти остаются своим каналом.
  `DialogTurnWindow.as_prompt_block` удалён вместе с посимвольными кэпами
  (`MemoryPromptBudget.per_turn_max_chars`/`user_turn_max_chars`); подсказки, выпавшие из окна,
  моделируются `system`-репликой `memory_facts`, а не синтетическим `user:`. Golden:
  `tests/golden/test_contextualizer_messages.py`.
  **Готово к вызову (D4b):** `domain/memory/known_facts.py::render_fact_blocks` — два блока из
  `ProfileFact` (`KNOWN FACTS` — подтверждённые, `PROFILE (UNCONFIRMED)` — выведенные), которые
  `build_messages` вставляет сразу после persona.
- `SPEC-002` — **I6 закрыт** (2026-11-18, Wave 6): `domain/turn/state.py` (`Requirement`,
  `TurnState`), `domain/ports/turn_state.py` (`TurnStateRepo`), `services/turn_state_service.py`
  (чтение в начале, одна запись в конце, `expected_version`); ветка
  `grounding_required_skip_rehydrate` удалена вместе с осью `grounding` в `decide_rehydrate`.
  **Дедуп чтения закрыт** (Wave 8): `services/attachment_read_memo.py` — per-turn memo
  `att:read:{id}:{seal}`, границы fail-closed (нет seal → без memo, `force_ocr` → мимо memo),
  метка `kind="memo"` в `palatium_attachment_read_total`.
  **Область хранения измерена и решена** (Wave 9): чекпоинтер держит `TurnState` только внутри
  хода — resume-roundtrip зелёный, следующий ход получает пустой поток (`{thread_id}:{task_id}`,
  `run_config.py:31-37`); `TurnState` реализован типизированной проекцией `sessions.context`
  (`SessionContextTurnStateRepo`: источник истины `turn_state`, legacy-ключ читается и
  зеркалируется). Подключение к живому ходу — вместе с adoption резолвера (§12 п.3).
- `SPEC-005` — **I8 закрыт** (2026-11-18, Wave 7): `domain/memory/profile_facts.py`
  (`ProfileFact` — проекция `memory.entries`, закрытый `ProfileSlot`, потолок ADR 0008 §2),
  `memory_recall.load_profile` (детерминированный `list_entries`, без `search` и LLM) и
  `application/services/identity_reply.py` (`render_identity_reply`, `repair_after_correction`).
  **Допуск и блок — Wave 9:** `ExtractAdmissionPolicy.profile_capture_signal`/`decide(user_text=…)`
  допускает extract на отклонённом оси ходу, если пользователь сам сказал о себе (только
  `user_text`, норма 060 обновлена); блоки фактов — `render_fact_blocks`
  (`domain/memory/known_facts.py`; `Message(system, memory_facts)` и `Message(system,
  memory_inferred)`, D4b), в прод-путь идут с `build_messages` (SPEC-003). Fast-path
  `identity_question` закрыт в Wave 22 (SPEC-004): метка в закрытом `TaskKind`, строка
  `memory_lookup` в таблице, узел `identity_reply`.
- `SPEC-004` — **adoption закрыт** (2026-11-19, Wave 22): `selectors.resolved_grounding` применяет
  `grounding_floor` (оверлей документа), `writer.resolve_presentation_owner` читает потолок
  `writer` из таблицы; `identity_question` идёт детерминированным путём без LLM-писателя.
  **Единица подсчёта решена (Wave 23): вариант (b) — все HTTP-запросы хода** (включая retry),
  поэтому `llm_calls` в `agent.turn.hops` совпадает с бюджетом, а эмбеддинги идут отдельным
  `embedding_calls`. Семантика исчерпания — поле `budget_exhausted_writer`
  (`deterministic` \| `honest_exit`, структурно от `writer`). Baseline «было» зафиксирован:
  `tests/golden/fixtures/turn_hops_2026-11-18.json` (18 ходов, 5 PASS / 13 FAIL) —
  `tests/golden/test_turn_hops_baseline.py` проверяет оценщик; снапшот воспроизводим через
  `scripts/export_turn_hops.py`. SLO меряет `hop_total_ms`; `hop_wall_over_budget` отвергнут
  чтением `hop_timings.py:129`. Открыто: runtime-принуждение
  `max_llm_calls`/`latency_budget_ms` — реализовано в SPEC-007: `Harness` останавливает
  запрос до отправки, узел перехватывает `BudgetExhaustedError`, ребро выбирает терминального
  писателя (`deterministic`/`honest_exit`, без LLM). Раскатка — `budgets.enforcement: shadow`
  (shadow до `2026-12-17`, SPEC-007 §5.1; enforce — по условиям §5, не по календарю); I13 ратифицирован в том же PR.
  **Три поправки (Wave 24):** `llm_calls` = `attempts` без `max()` (+ error
  `turn_tokens.meter_bypass`, если usage-сэмплов больше, чем запросов); baseline помечен
  `unit="successful_calls"` + обязательный `unit_note`, рядом с `llm_calls` логируется
  `llm_calls_successful`; `budget_exhausted_writer` — обязательное поле строки (YAML — единственный
  источник, отсутствие ключа падает на загрузке). Семантика `hop_wall_over_budget`
  (`io_slow and not exceeded`) запинена `tests/contract/test_hop_wall_over_budget_semantics.py`.
  Матрица решений по всем `TaskKind` закрыта `tests/golden/test_budgets.py`; потолок writer'а —
  `tests/contract/test_writer_ceiling.py`.
  Аудит ратификации I1–I12 — [`ratification-audit-2026-11-19.md`](ratification-audit-2026-11-19.md).
- Ратифицировано: `I1`, `I2`, `I3`, `I4`, `I5`, `I6`, `I7`, `I8`, `I9`, `I10`, `I11`, `I12`,
  `I13` (2026-11-18; `I13` — 2026-11-19, вместе с SPEC-007), `I14`, `I15`, `I16`, `I17`,
  `I18`, `I19`, `I20` (2026-11-20: `I14`–`I19` — аудит приборов,
  [`../audit/harness-audit-2026-11-20.md`](../audit/harness-audit-2026-11-20.md); `I20` —
  аудит диалога, [`../audit/dialog-audit-2026-11-20.md`](../audit/dialog-audit-2026-11-20.md)),
  `I21` (2026-11-23: гарантия и метка доверия не в канале модели — ADR 0022/0023,
  `tests/invariants/test_i21_trust_is_not_model_material.py`, структурная AST/схемная
  проверка + мутации в ratchet),
  `I22` (2026-11-26: перефразировать запрос могут только `verified`-факты и пины треда —
  ADR 0008/055, `tests/invariants/test_i22_rewrite_uses_only_trusted_memory.py`:
  поведенческая проверка `rewrite_hint_texts` + AST-стражи на путь Contextualizer),
  `I23` (2026-12-01: overflow истории писателя → extractive compaction, ask = `raw_user_text` —
  ADR 0028, `tests/invariants/test_i23_writer_history_compacts_not_drops.py`)
  и meta-ратчет — полный набор `I1`–`I23`, `--run` зелёный по каждому.
  **Мутационный аудит (2026-11-19):** каждый продовый guard гасился, модуль инварианта краснел;
  декоративных гейтов нет, с ратификации не снят никто — детали в
  [`ratification-audit-2026-11-19.md`](ratification-audit-2026-11-19.md).
- Гейт становится блокирующим по одному инварианту за раз: `tests/invariants/ratchet.json`.
- Все открытые вопросы §«Открытые вопросы» закрыты решениями от 2026-11-18 (кроме явно
  перенесённых в отдельный PR — см. SPEC-004 п.3).
