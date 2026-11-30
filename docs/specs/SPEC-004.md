# SPEC-004 · Политика маршрутизации и единственный writer

| | |
|---|---|
| Инварианты | I2 (`grounding=required ⇒ retrieve`), I11 (writer — воркер) |
| Волна | P0-4 |
| Зависит от | SPEC-001, SPEC-002 |
| ADR | 0001 (latency), 0009 (supervisor/workers), 0011 (budgets) |
| Статус | реализовано (Wave 22, 2026-11-19): `policy.yaml` + `policy.py` (load/validate, fail-fast на старте), adoption таблицы в `selectors`/`writer`, fast-path `identity_question` (agentless `identity_reply`, 0 LLM). Открыто: golden-матрица 18 реальных ходов «было → стало» (§8) — требует живых логов |

## 1. Проблема и что ломается сейчас

```
agent.turn.grounding grounding=required strategy=reason_only reason='needs user file contents'
answer.writer writer=formatter reason=shape_requested            # 11 из 18 ходов
hop_total_ms=11368 hop_budget_ms=9000 llm_calls=2                # ход «привет»
llm_calls=15 cost_usd_total=0.0589                               # ход ff8ba8db
```

Политика хода размазана по `nodes.py` (67 КБ) и `selectors.py` (24 КБ): маршрут, writer,
бюджет и grounding принимаются разными ветвлениями в разных местах. Следствия: обязательный
grounding обходится через `reason_only`, прозу пишет formatter (новые факты в обход воркера),
приветствие идёт через 7 узлов и 2 LLM-вызова.

## 2. Scope

- `src/palatium_ai/application/orchestration/policy.yaml` (новый) — единственная таблица хода.
- `src/palatium_ai/application/orchestration/policy.py` (новый) — загрузка, валидация, fail-fast.
- `src/palatium_ai/domain/policies/types.py` — **одна** правка закрытого перечня (см. §6).
- `selectors.py`, `writer.py`, `intent_service.py` (`process_stream`), `cost_budget.py`.

## 3. Вне scope

- Новые агенты/узлы (ADR, 000).
- Переписывание `nodes.py` целиком: спека выносит **политику**, не тела узлов.
- Промпты агентов.

## 4. Политика

```yaml
# src/palatium_ai/application/orchestration/policy.yaml
version: 1

# Ключ — task_kind из domain/policies/types.py (закрытый перечень).
# В файле строка записана блочно (поле на строку) — здесь компактно для чтения.
intents:
  social_conversation:  {strategy: format_only,          grounding: none,     writer: formatter, tier: fast,     max_llm_calls: 3, latency_budget_ms: 3000,  budget_exhausted_writer: deterministic}   # 1/1500 → 2/3000 (ADR 0020) → 3 (R1-запас, D9-2)
  identity_question:    {strategy: memory_lookup,        grounding: none,     writer: null,      tier: fast,     max_llm_calls: 1, latency_budget_ms: 800,   budget_exhausted_writer: deterministic}
  capability_discovery: {strategy: reason_only,          grounding: none,     writer: formatter, tier: fast,     max_llm_calls: 4, latency_budget_ms: 3500,  budget_exhausted_writer: deterministic}   # 1 → 4 (D11: писателю строки нужен вызов); 2000 → 3500 (D10, cache-free p95 3395)
  clarification_needed: {strategy: clarify,              grounding: none,     writer: null,      tier: fast,     max_llm_calls: 1, latency_budget_ms: 1200,  budget_exhausted_writer: deterministic}
  response_formatting:  {strategy: format_only,          grounding: none,     writer: formatter, tier: fast,     max_llm_calls: 3, latency_budget_ms: 3000,  budget_exhausted_writer: honest_exit}   # 3 = R1-запас под повтор метки
  knowledge_request:    {strategy: retrieve_then_reason, grounding: optional, writer: worker,    tier: frontier, max_llm_calls: 6, latency_budget_ms: 25000, budget_exhausted_writer: honest_exit}
  multi_step_workflow:  {strategy: retrieve_then_reason, grounding: optional, writer: worker,    tier: frontier, max_llm_calls: 8, latency_budget_ms: 30000, budget_exhausted_writer: honest_exit}
  tool_execution:       {strategy: direct_tool_call,     grounding: optional, writer: worker,    tier: standard, max_llm_calls: 6, latency_budget_ms: 20000, budget_exhausted_writer: honest_exit}   # 4 → 6 (2026-11-26: здоровая 4 + одна ревизия 2; `budgets.max_revisions` стало живым)

# Оверлей: документная работа поднимает grounding до required независимо от intent.
grounding_overlay:
  intents: [knowledge_request, multi_step_workflow]
  when_resolved_attachment: true

budgets:
  max_revisions: 1
  max_cost_usd_per_turn: 0.03

invariants: [I1, I2, I6, I11]
```

```python
# src/palatium_ai/application/orchestration/policy.py
class TurnPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy: ExecutionStrategy
    grounding: GroundingMode
    writer: PresentationOwner | None  # None = детерминированный шаблон, писателя нет
    tier: AbstractModelTier
    max_llm_calls: int = Field(ge=0)
    latency_budget_ms: int = Field(gt=0)
    budget_exhausted_writer: BudgetExhaustedWriter  # deterministic | honest_exit


def load_policy(path: Path) -> PolicyTable: ...
def validate_policy(table: PolicyTable) -> None:
    """Fail-fast на старте приложения (ошибка конфигурации — не runtime-сюрприз):
    I2:  grounding == "required" ⇒ strategy == "retrieve_then_reason"
    I11: grounding == "required" ⇒ writer == "worker"
    writer == "worker" ⇒ strategy ∈ {"retrieve_then_reason", "reason_only",
                                     "code_sandbox", "data_analysis", "direct_tool_call"}
    writer == "formatter" ⇒ strategy ∈ {"format_only"}
    max_llm_calls == 0 ⇒ writer is None
    strategy == "memory_lookup" ⇒ writer is None и max_llm_calls ≤ 1   # один вызов — классификатор
    budget_exhausted_writer == "honest_exit" ⇔ writer == "worker" (I1/I2)
    tier ∈ AbstractModelTier
    """
```

Изменения: `selectors.py` читает `TurnPolicy` вместо `if intent == …`; `writer.py::decide_and_record`
отдаёт `worker` для документных задач, `formatter` — только рендер без новых фактов;
`intent_service.py::process_stream` для `identity_question` **не запускает граф** (fast-path);
`cost_budget.py` обеспечивает `max_llm_calls` и `max_cost_usd_per_turn` с честным выходом.

> **Статус на 2026-11-19 (Wave 23).** Таблица, оверлей и потолок writer'а приведены в код
> (`selectors.resolved_grounding`, `writer.resolve_presentation_owner`), fast-path
> `identity_question` закрыт узлом `identity_reply` (ноль LLM на пути ответа; единственный
> вызов строки — классификатор, §10 п.4 и S3 ниже). Единица
> подсчёта `max_llm_calls` **решена владельцем** (§10 п.4, вариант (b)): считаются все
> запросы хода, поэтому `llm_calls` в `agent.turn.hops` теперь включает и неудачные попытки
> ретраев (`_note_model_request` на границе одного запроса), а эмбеддинги идут отдельным
> счётчиком `embedding_calls`. Сохранён baseline 18 ходов «было → стало» (§8).
> **Runtime-принуждение `max_llm_calls`/`latency_budget_ms` по-прежнему не реализовано**:
> числа валидируются на старте и закреплены матрицей `tests/golden/test_budgets.py` и
> baseline-снапшотом, но ни один узел не прерывает ход по исчерпании бюджета. Семантика
> исчерпания уже зафиксирована полем `budget_exhausted_writer` (валидируется против `writer`),
> чтобы проводка guard'а была правкой кода, а не новым продуктовым решением.

## 4.1 Вердикт критика — диспозиция, а не запись в лог (I10)

I10 требует: `severity >= medium` **блокирует или переписывает** ответ. Логирование
нарушения — не решение, поэтому нужен чистый шов между «критик нашёл» и «ответ ушёл».
`domain/policies/critic.py` уже отвечает на другой вопрос («запускать ли критика»);
этот шов ортогонален ему и живёт рядом.

```python
# src/palatium_ai/domain/policies/critic_verdict.py
CriticSeverity = Literal["low", "medium", "high"]


class CriticVerdict(BaseModel):
    """Минимальный вердикт: серьёзность + короткое описание для оператора."""

    model_config = ConfigDict(frozen=True)

    severity: CriticSeverity
    summary: str = Field(min_length=1, max_length=500)


def blocks_answer(verdict: CriticVerdict) -> bool:
    """I10: severity >= medium ⇒ блокировка/переписывание. ``low`` — совет, не остановка."""
    return verdict.severity != "low"
```

Граф обязан вызвать `blocks_answer` **до** финализации ответа; ветка «записали метрику и
отправили как есть» — нарушение I10, а не смягчение. Тест —
`tests/invariants/test_i10_critic_blocks_on_medium.py`.

## 5. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| Таблица ключуется `task_kind` (7 значений), а не «интентами» черновика | `TaskKind` — закрытый Literal в `domain/policies/types.py` (055). `document_analysis`, `legal_compliance`, `data_extraction`, `code_generation` — это `ResponseShape`/домен, а не ось намерения | Завести второй перечень «intents» рядом с `TaskKind` — второй SoT |
| В закрытый перечень добавляется **одно** значение `identity_question` | Иначе «0 LLM на вопрос о себе» (SPEC-005) невыразимо: классификатор физически не может выдать метку, которой нет. Правка Literal — единственное место (010), с комментарием-обоснованием (055) | Кодировать вопрос о себе через `social_conversation` + проверка текста в узле — точечный хардкод (055) |
| `memory_lookup` добавляется в `ExecutionStrategy`; `direct_reply` — нет | `direct_reply` = существующий `format_only` (social уже идёт через него, `LOW_RISK_ROUTE_STRATEGIES`). Второе имя для того же — рассинхронизация | Добавить оба значения «как в черновике» |
| `writer` использует `PresentationOwner` + `None` | `PresentationOwner = Literal["worker","formatter"]` уже есть; «deterministic» — это отсутствие писателя, а не третий писатель | Добавить третье значение `deterministic` |
| Тиры — `AbstractModelTier` (`frontier/standard/fast`) | `core/types/model_registry.py`; перевод в runtime-тир и алиас шлюза — `abstract_tier_for()` / `resolve_tier_binding()` | Дублировать `tier-small|mid|frontier` в policy.yaml |
| Валидация на старте, а не в узле | 055/035: конфигурация ломается один раз и громко | Проверять в рантайме на каждом ходе |

## 6. Gherkin

```gherkin
Feature: I2/I11 — политика управляет ходом

  Scenario Outline: Матрица валидна
    When загружается policy.yaml
    Then для каждого intent с grounding="required" strategy == "retrieve_then_reason"
    And writer == "worker" и max_llm_calls >= 1

  Scenario: Битая политика не стартует
    Given policy.yaml содержит grounding="required" и strategy="reason_only"
    When приложение запускается
    Then validate_policy падает с указанием intent и нарушенного инварианта

  Scenario: Приветствие
    When пользователь пишет "привет"
    Then llm_calls <= 1 и hop_total_ms <= 1500
    And узлы researcher/critic/formatter не запускаются

  Scenario: Вопрос о себе
    When пользователь пишет "как меня зовут?"
    Then task_kind="identity_question", llm_calls == 0
    And ответ содержит имя из facts и не содержит "Palatium AI"

  Scenario: Обязательный grounding не обходится
    Given intent="knowledge_request", resolved_attachment=None
    Then ход завершается clarify, strategy != "reason_only"

  Scenario: Бюджет вызовов
    When исчерпан max_llm_calls
    Then новые LLM-вызовы запрещены
    And пользователь получает частичный результат с missing[]

  Scenario: Форматтер не выдумывает
    Given worker вернул 5 findings
    When formatter рендерит ответ
    Then в ответе нет утверждений, отсутствующих в findings (n-gram overlap)
```

## 7. Тесты

- `tests/invariants/test_policy_matrix.py` — параметризация по всем `task_kind` и оверлею.
- `tests/invariants/test_i11_single_writer.py`.
- `tests/contract/test_policy_fail_fast.py` — битые конфигурации из таблицы правил.
- `tests/contract/test_fast_path.py` — `identity_question` без researcher/critic/formatter; LLM-вызовы только классификатор, профиль читается `list_entries` (не `search`).
- `tests/contract/test_writer_ceiling.py` — потолок `writer` из строки таблицы: `null` → `policy_deterministic`, `formatter` → `policy_formatter`, worker-строка не «поднимается» таблицей и не блокируется ей; `ANSWER_WRITER_MODE=formatter` перекрывает любую строку (рычаг отката).
- `tests/golden/test_identity_fast_path.py` — живой ход через `IntentService` на реальном классификаторе: verified-имя утверждается, inferred — переспрашивается, пустой профиль — один вопрос; в каждом кейсе `llm_calls` writer-пути = 0, карточек нет.
- `tests/golden/test_budgets.py` — матрица решений по всем `TaskKind`: узел `route_after_intent`, маршрут Supervisor, стратегия планировщика (или `memory_lookup` из строки для fast-path), потолки строки и `budget_exhausted_writer`.
- `tests/golden/test_turn_hops_baseline.py` + `tests/golden/fixtures/turn_hops_2026-11-18.json` — baseline «было»: 18 ходов из `agent.turn.hops` (id выброшены), оценщик обязан выдать ровно 5 PASS / 13 FAIL и совпасть по `fail[]` на каждом кейсе потолками, закреплёнными в `meta.ceilings` (ADR 0020). Фикстура **не перезаписывается** после фиксов.
- `tests/contract/test_turn_budget_contract.py` — синтетика на `judge_turn`: граница строго `>`, вердикт по каждой оси, маппинг осей в `fail[]`.
- `tests/unit/test_export_turn_hops.py` — `scripts/export_turn_hops.py`: dry-run без записи, скраббинг id/сумм, отчёт.
- `tests/unit/test_turn_tokens.py`, `tests/unit/test_harness.py` — `llm_calls` учитывает неудачные попытки, `embedding_calls` не завышает `llm_calls`.
- `tests/unit/test_ci_web_tests_job.py` — отдельный job `web-tests` в `.github/workflows/ci.yml` для `web/tests/unit/pending-orb.test.ts` (локально не запускается: нет Node).

## 8. DoD

- Таблица маршрутизации по ходам «было → стало»: **матрица решений закрыта**
  (`tests/golden/test_budgets.py`: узел, маршрут, стратегия, writer и потолки для каждого
  `TaskKind`), **живые 18 ходов зафиксированы как baseline «было»** —
  `tests/golden/fixtures/turn_hops_2026-11-18.json` (5 PASS / 13 FAIL против таблицы §4).
  Тест проверяет **оценщик**, а не систему: `fail[]` в фикстуре — ожидаемый вердикт на момент
  до фиксов. После фиксов снимается **новый** файл `turn_hops_<дата>.json`; старый не
  перезаписывается, иначе теряется доказательство «было → стало». Снапшот воспроизводим через
  `scripts/export_turn_hops.py` (обязательный `--unit`, dry-run по умолчанию, скраббинг
  идентификаторов, отчёт).
  **Потолки закрепляются в снапшоте (2026-11-23, ADR 0020).** Фикстура «было» несёт
  `meta.ceilings` — строки таблицы, действовавшие в день съёмки (social 1 / 1500,
  knowledge 6 / 25000, cost 0.03). Без этого правка таблицы, разрешённая самим фиксом,
  молча переписывает половину «было»: ADR 0020 поднял `social_conversation.max_llm_calls`
  1 → 2 (чтобы фатику писал модель), и `social_01..03` перестают быть находками — headline
  §8 падает с 11 до 8 ходов, вышедших за `calls`. Историческое измерение судится потолками
  своей эпохи; снапшот **без** `meta.ceilings` (post-fix) — действующей таблицей, и
  расхождение остаётся красным. Загрузка fail-closed: наполовину запиненный файл
  отвергается, иначе один снапшот судился бы двумя таблицами. Закреплено
  `test_the_pinned_ceilings_are_the_pre_fix_table`,
  `test_the_shipped_table_alone_would_rewrite_the_baseline`,
  `test_a_snapshot_without_pinned_ceilings_is_judged_by_the_shipped_table`,
  `test_a_partly_pinned_snapshot_is_rejected_at_load`.
  **Единица снапшота (Wave 24).** Pre-fix измеритель считал успешные вызовы: в логе 18.11 —
  121 `POST /chat/completions` против 107 `cost_tracker.record`. Поэтому `meta` фикстуры несёт
  `unit="successful_calls"` и обязательный `unit_note` («pre-fix meter counted successes only»),
  а post-guard снимок будет `unit="all_llm_calls"`: его числа **≥** pre-fix по построению, и
  вычитать одно из другого запрещено. Сравнение «было → стало» — по `fail[]` покасесно
  (сколько ходов вышло из бюджета), плюс `llm_calls_successful` в событии как старая ось.
- «привет» ≤ 1.5 с и ≤ 1 LLM-вызов; документный ход ≤ 6 вызовов и ≤ $0.03 —
  **числа объявлены строкой таблицы и проверяются на старте; runtime-принуждение не
  реализовано** (§4). Семантика исчерпания зафиксирована (`budget_exhausted_writer`), поэтому
  проводка guard'а — правка кода, а не продуктовое решение.
- Авторитетная величина SLO — `hop_total_ms` (§10 п.7); `hop_wall_over_budget` как бюджетный
  сигнал отвергнут по коду, а не по названию.
- `nodes.py` уменьшился; в отчёте — LOC до/после и список вынесенных функций
  (**открыто**: таблица вынесена в `policy.yaml`/`policy.py`, но тела узлов не переносились —
  §3 вне scope этой волны).

## 9. Enforcement

I2/I11 в `ratchet.json`. Пока тесты красные, job `invariants` не блокирует; после зелёного —
`validate_policy` делает нарушение невозможным на старте приложения.

## 10. Открытые вопросы (требуют подтверждения владельца)

1. Расширение `TaskKind` значением `identity_question` — изменение публичного контракта оси
   (055: закрытый перечень, расширение только с обоснованием). Подтвердить до реализации.
   — **решено (Wave 0, 2026-11-18): расширяем.** Обоснование: I8 требует ответа о пользователе
   из facts-хранилища без LLM; переиспользовать `factual_question` нельзя — он тянет retrieve
   по вложениям и делает вопрос о пользователе похожим на вопрос о документе. Перечень 055
   правится в том же PR (088), ADR не нужен: новая нода/агент не появляется.
2. Расширение `ExecutionStrategy` значением `memory_lookup` — то же. Альтернатива без правки
   контракта: `direct_tool_call` + инструмент фактов, но это лишний tool call на ход с 0 LLM.
   — **решено (Wave 0, 2026-11-18): расширяем `memory_lookup`.** Обоснование: `direct_tool_call`
   семантически означает «инструмент выбрала модель», а здесь выбор детерминированный; лишний
   tool call на каждом identity-ходе — прямая цена без выгоды. Перечень 055 правится в том же
   PR (088).
3. Расхождение нормы и кода, обнаруженное при сверке (в scope этой спеки не чинится):
   055 объявляет low-risk набор `{ack_only, format_only, small_talk}`, а в
   `domain/policies/types.py` `LOW_RISK_ROUTE_STRATEGIES = {"format_only"}`. Нужен отдельный PR.
   — **решено (Wave 0, 2026-11-18): отдельный PR, эта спека расхождение не чинит.** До того
   норма = 055 (закон выше кода), код помечен как известное расхождение; «починить заодно»
   здесь запрещено (005: один PR = одна спека). PR P0-4 добавляет в свой DoD ссылку на issue
   расхождения, чтобы оно не потерялось.

4. **Единица подсчёта `max_llm_calls` — решено (владелец, Wave 23, 2026-11-19): вариант (b),
   ВСЕ вызовы хода.** Один юнит с уже логируемым `llm_calls` в `agent.turn.hops`; вариант (a)
   вводил бы производный счётчик, которого в логах нет, и фикстура мерила бы одно, guard
   принуждал другое, а SLO-таблица показывала третье. Классификатор — не накладные расходы, а
   44–48 % латентности social-ходов (`1952` из `4050` мс; `1443` из `3296` мс) и ~5.5 k токенов
   на каждом ходу, включая «привет»; вывести его из бюджета — значит освятить слепое пятно там,
   где болит. Бюджет ограничивает то, что платит и ждёт пользователь.
   **Числа под текущее поведение не поднимаются**: переход (a) → (b) при том же числе —
   ужесточение, I12 не нарушается. Потолки (см. таблицу §4) достигаются детерминированным
   pre-route (SPEC-004), а не ростом лимита. Единственная правка продуктового числа —
   `response_formatting: 1 → 2` (минимум пайплайна: маршрутизация + писатель); подгонять потолок
   под наблюдаемый перерасход запрещено.
   Уточнения, выявленные при сведении таблицы с baseline 18 ходов (§8), подписаны там же:
   `clarification_needed: 0 → 1` (нулевой потолок недостижим, если считать все вызовы:
   классификатор уже отработал; карточка при этом остаётся детерминированной) и
   `response_formatting: latency_budget_ms 8000 → 3000` (8000 прятал real-latency проблему).
   **S3 (2026-11-21): `identity_question: 0 → 1` — та же арифметика, пропущенная в Wave 23.**
   Ответ читается из facts (нулевой вызов на пути ответа), но метку «вопрос о пользователе»
   ставит классификатор, то есть единица уже израсходована. С нулём таблица и метр расходились
   по построению: `judge_turn` считал каждый profile-ход нарушением `calls`, а валидатор
   требовал ровно ноль. Валидатор теперь запрещает **второй** вызов
   (`max_llm_calls > 1` ⇒ I8), а не первый; регресс закреплён
   `tests/invariants/test_policy_matrix.py` («ни одна строка не разрешает меньше вызовов, чем
   классификатор, который всегда платит») и `tests/contract/test_turn_budget_guard.py`
   (один вызов внутри строки, второй — стена).
   Отвергнуто: (a) бюджет пути ответа; подъём потолков до наблюдаемых значений; третий писатель
   `deterministic` (это отсутствие писателя, а не новый); лимит только на «полезные» вызовы.

5. **Семантика исчерпания бюджета — решено (владелец, Wave 23): поле
   `budget_exhausted_writer: deterministic | honest_exit`.** `social / identity / capability /
   clarify / response_formatting` → `deterministic` (шаблонный ответ; приветствие не должно
   ломаться от счётчика), grounded-интенты (`knowledge / document / legal / workflow / tool`) →
   `honest_exit` с `missing[]` (какой файл/страница/требование не обработаны); проза без evidence
   не выдаётся никогда (I1/I2). Зафиксирована **структурной связью с `writer`**, а не отдельной
   колонкой на усмотрение: `writer == "worker"` ⇒ `honest_exit`, иначе `deterministic`;
   несоответствие — ошибка конфигурации на старте. Отвергнуто: «извините, бюджет кончился» как
   ответ для social/identity (пользователь не просил считать наши токены); третий режим
   `ask_human` (HITL на исчерпание лимита — задержка вместо ответа).

6. **Что считается вызовом — решено (владелец, Wave 23).** Считается каждый HTTP-запрос к
   модели: retry, repair-повтор после невалидной схемы, параллельные вызовы, vision-tier.
   Поэтому `attempts` растёт на границе **одного** запроса (`_note_model_request`) до отправки —
   упавшая попытка тоже стоит денег и времени. Не считаются эмбеддинги и локальный OCR, но они
   обязаны быть счётчиком `embedding_calls` в том же событии (115 embed-запросов за сессию не
   должны остаться вне контроля); бюджет для них — P1, не сейчас.
   **Уточнение Wave 24 (один счётчик, без `max()`):** `llm_calls == attempts` буквально.
   Usage-сэмпл не может существовать без запроса, поэтому `usages > attempts` — не норма, а
   обход метерики (какой-то путь шлёт запрос мимо `_note_model_request`); `max()` прятал это
   расхождение, теперь пишется `turn_tokens.meter_bypass` (error) и в тестах стоит `assert`.
   Рядом логируется `llm_calls_successful` — прежняя ось, чтобы сравнение «было → стало»
   оставалось осмысленным (см. §8).

7. **Авторитетная величина для SLO — решено (Wave 23): `hop_total_ms`.** Проверено чтением
   кода, а не по названию поля. `hop_timings.py:117-129`: `exceeded = resolved > 0 and
   agent_total > resolved` → `hop_budget_exceeded`; `hop_wall_over_budget = resolved > 0 and
   wall_total > resolved and not exceeded` — то есть **по построению дополнение** к
   `hop_budget_exceeded` и означает «медленно из-за внешнего I/O при не превышенном бюджете
   агентной работы». `intent_graph_runner.py:730-771` (`_emit_hop_observability`) это подтверждает:
   при `hop_budget_exceeded` — WARNING `agent.turn.slow` + метрика, а `hop_wall_over_budget` —
   только INFO `agent.turn.slow_io` с комментарием «reported, but it must not count as an
   agent-budget violation». При `hop_io_ms == 0` (все 18 ходов baseline: `agent_ms == total_ms`, `io_ms = 0`)
   `wall_total == agent_total`, поэтому поле **не может** стать `True` — наблюдаемые `False`
   верны, но информативны только при реальном I/O.
   Следствие: SLO меряет `hop_total_ms`; `hop_budget_exceeded` — внутренний сигнал агентной
   работы; `hop_wall_over_budget` — маркер медленного I/O, **не бюджетный сигнал**, и в SLO не
   используется. Отвергнутая альтернатива: считать превышением `hop_wall_over_budget` —
   он по контракту исключает превышение, то есть дал бы ноль нарушений при 13 реальных.

## 11. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc, 055 и docs/specs/SPEC-004.md.
Реализуй спеку целиком: policy.yaml → policy.py (загрузка+валидация) → селекторы → бюджеты → тесты.
Запрещено: менять тесты/пороги, `if intent == "..."` в узлах, новые ноды, второй перечень осей,
«временный» обход политики, дублирование tier-литералов.
Сначала покажи план и список сигнатур. После реализации: вывод pytest,
таблицу маршрутизации 18 ходов, diff-объяснение построчно (я junior).
```
