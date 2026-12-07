# SPEC-007 · Turn Budget Guard (жёсткий стоп + терминальный писатель)

| | |
|---|---|
| Инварианты | I13 (новый), опирается на I1/I2/I7/I11/I12 |
| Волна | P0-7 (после аудита закона 2026-11-19) |
| Зависит от | SPEC-004 (таблица `policy.yaml`, единица «все вызовы хода», baseline 18 ходов) |
| Статус | реализовано в этой волне: guard в `Harness`, перехват в `node_runtime`, решение на рёбрах, терминальный рендер в `writer.py`, `enforcement: shadow` |

## 1. Проблема

SPEC-004 зафиксировала **потолок** вызовов на ход (`max_llm_calls`) и baseline: 13 из 18
ходов 2026-11-18 вышли за него (лидер — `document_analysis`, 15 вызовов, $0.0589). До сих пор
потолок был **только измерением после хода**: ничто не мешало узлу сделать 16-й вызов, а
«решение на ребре» этого не исправляет — к моменту решения деньги уже потрачены.

Поэтому ролей три, а не две:

| Слой | Роль | Что делает |
|---|---|---|
| `Harness` | счётчик + жёсткий стоп | перед отправкой читает остаток; при нуле не шлёт, бросает `BudgetExhaustedError` |
| Узел (`node_runtime`) | перехват | ловит `BudgetExhaustedError`, пишет `budget_exhausted` в state, не ретраит и не считает сбоем узла |
| `route_after_*` | решение | читает флаг и уводит ход в `formatter`, который рендерит ответ по `budget_exhausted_writer` |

## 2. Scope

- `domain/policies/turn_budget.py` — `TurnBudget`, `TurnMeter`, `BudgetHeadroom`,
  `BudgetExhaustedError`, `headroom`, `pre_send_decision`, `request_timeout_cap_seconds`.
- `application/orchestration/turn_budget.py` — `build_turn_budget`, `enforcement_mode`,
  `bind_current_turn_budget`.
- `application/services/turn_budget_guard.py` — слот хода, `pre_send_gate`, `current_headroom`.
- `agents/harness.py` — `pre_send_gate()` на обоих путях (`generate` и `stream`), кламп
  таймаута, `BudgetExhaustedError` вне retry/backoff.
- `orchestration/nodes.py`, `selectors.py`/рёбра, `node_runtime.py`, `state.py` — перехват и
  маршрутизация; `writer.py` — терминальный рендер.
- `policy.yaml` → `budgets.enforcement: off | shadow | enforce`.
- Тесты: `tests/contract/test_turn_budget_guard.py`, `tests/invariants/test_i13_turn_budget.py`,
  `tests/contract/test_shadow_governance.py`, `tests/contract/test_budget_exception_name.py`,
  `tests/contract/test_terminal_writer_priority.py`, `tests/unit/test_measure_slo_shadow_report.py`.
- `scripts/measure_slo.py` → `--shadow-report`: срез по интентам и осям на живом shadow-трафике.

## 3. Вне scope

- Переименование `hop_wall_over_budget` (семантика запинена контрактным тестом
  `tests/contract/test_hop_wall_over_budget_semantics.py`, кандидат имени — `hop_io_slow`).
- Новые метрики, изменение потолков и SLO-чисел.
- Post-fix снапшот `turn_hops_<date>_post_guard.json` — отдельный шаг после `enforce`.

## 4. Контракты (как реализовано)

```python
# domain/policies/turn_budget.py — чистая логика, без I/O и без часов
class TurnBudget(BaseModel):  # frozen
    max_llm_calls: int
    latency_budget_ms: int
    max_cost_usd: float
    started_at_monotonic: float  # тот же старт, что у hop_total_ms


class TurnMeter(BaseModel):  # снимок единственного счётчика
    llm_calls: int  # TurnTokenCollector.attempts
    cost_usd: float


def headroom(budget: TurnBudget, meter: TurnMeter, *, now: float) -> BudgetHeadroom: ...
def pre_send_decision(room: BudgetHeadroom) -> Literal["send", "exhausted"]: ...
def request_timeout_cap_seconds(room: BudgetHeadroom) -> float: ...


class BudgetExhaustedError(Exception):  # single canonical name (N818); no alias
    axis: BudgetAxis
    limit: float
    actual: float
```

`build_turn_budget(row, *, turn_started_at)` живёт в `application/orchestration/turn_budget.py`:
Harness получает бюджет через слот (`DI` через ContextVar), а не импортирует `policy.yaml` —
направление зависимостей не меняется (`check_import_layers.py`).

### Шесть обязательных деталей — и где каждая закрыта

1. **Один счётчик.** `meter_from_collector` читает `core/observability/turn_tokens.py`
   (`attempts` + сумма `usages.cost_usd`). Второго счётчика в Harness нет.
2. **Один старт часов.** `HopTimingCollector.started_at_monotonic` создаётся в
   `intent_graph_runner` и передаётся в `turn_budget_slot(...)`; guard и `hop_total_ms`
   не могут разойтись.
3. **Таймаут = остаток.** `request_timeout = min(per_call_timeout, cap)` в harness;
   `remaining <= 0` ⇒ запрос не отправляется (`pre_send_gate` бросает до `_note_model_request`).
4. **`BudgetExhaustedError` не ретраится.** `_is_retryable_llm_call` возвращает `False`;
   `call_llm`/`call_llm_stream`/`execute_with_guardrails` пробрасывают его без переупаковки;
   агентские `except Exception` получили `except BudgetExhaustedError: raise`.
5. **Терминальные писатели без LLM.** `writer.render_budget_exhausted` рендерит шаблон из
   `findings`/`missing[]` (honest_exit) или greeting/template (deterministic). Второго писателя
   нет (I11), «ещё один вызов, чтобы сказать, что вызовов нет» запрещён (I12).
6. **Стрим не обрывается молча.** Отказ приходит из `_stream_once` до первого чанка; ход
   доходит до `formatter` и заканчивается терминальным документом.

## 5. Раскатка: shadow → enforce

```yaml
budgets:
  enforcement: shadow        # off | shadow | enforce
```

- `shadow` — вердикт считается, пишется `turn.budget.would_exhaust`, ход **не прерывается**
  (поведение-нейтрально: ни отказа, ни клампа таймаута).
- `enforce` — включается **по одному интенту**, начиная с `social_conversation` (детерминированный
  писатель, низкая цена ошибки UX; затем остальные строки по shadow-отчёту). Не глобальный flip.
- **Shadow живёт ≤1 спринт: дедлайн 2026-12-17** (продление +14д от 2026-12-03, §5.1). Переход в
  `enforce` — запись в `tests/invariants/ratchet.json` и строка в `docs/slo.md`; после `enforce`
  снимается post-fix снапшот (новый файл, старый не перезаписывается).
- **Оси в таблице «было → стало».** Shadow-отчёт считает `attempts` (`llm_calls`): guard режет
  *запросы*, а не успехи. В таблице «было → стало» сравнивать `llm_calls_successful` (старая
  ось = успехи), attempts показывать отдельной колонкой: `attempts ≥ successes` по построению,
  и смешение осей делает сравнение недействительным (`export_turn_hops.py --unit` это и
  запрещает).
- **Решение о переходе — по данным, а не по календарю** (все три условия обязательны):
  1. **Перемер с обходом кэша gateway** — серии с доказанным `cache_bypass` /
     `extra_body.cache.no-cache` (как D10; иначе p95 кэша, не модели).
  2. **Пересчёт D10** — `scripts/measure_intent_latency.py` / hop p95 по узлам на cache-free
     логе; потолки строк сверяются с `policy.yaml` до любого enforce.
  3. **Shadow-отчёт** —
     `uv run python scripts/measure_slo.py --shadow-report --input <log.jsonl> [--json]` —
     сколько ходов и по каким осям срезал бы `enforce`, и сколько вызовов/долларов срез
     снимает. Ход с вердиктом, но без `agent.turn.hops`, попадает в `unfinished`, а не в
     нулевую экономию.
  4. Первый enforce-интент — `social_conversation`; остальные — отдельным PR после отчёта.

### 5.1 Продление shadow (запись, которую читает тест)

Дедлайн — это данные, а не память человека. `enforcement: shadow` допустим только если
`shadow_deadline` ещё не наступил **или** в таблице ниже есть запись о продлении: новая дата
в будущем, причина и подпись владельца. Проверяет
`tests/contract/test_shadow_governance.py`; отсутствующая строка, пустая причина,
просроченная или не удлиняющая срок дата — красный тест, а не тихое продление (I12).

| axis | new_deadline | reason | owner |
|---|---|---|---|
| all | 2026-12-17 | +14d from 2026-12-03 (renewed 2026-12-02; confirmed 2026-12-03): original shadow window ended today; keep measuring under shadow. Enforce stays off until §5 conditions are all met: (1) cache-bypass remeasure, (2) D10 latency recalc vs policy.yaml, (3) shadow-report on live log, (4) first enforce intent = social_conversation only (not global flip) | platform/backend |

## 6. Gherkin

```gherkin
Scenario: Седьмой вызов не уходит (лимит 6)
  Then pre_send_gate бросает BudgetExhaustedError(axis=calls), провайдер не вызван
  And llm_calls == 6, попытка не засчитана

Scenario: Терминальный ответ без LLM
  When бюджет исчерпан и budget_exhausted_writer=honest_exit
  Then документ собран шаблоном из findings и missing[], status=partial
  And новых LLM-вызовов нет

Scenario: Приветствие не ломается
  Given social_conversation, бюджет 1
  Then ответ детерминированный, содержит имя из facts, без извинений про бюджет

Scenario: Один вызов не пробивает стену
  Given остаток 1200 мс
  Then request_timeout == 1.2 s

Scenario: Исчерпание не ретраится
  Then _is_retryable_llm_call(BudgetExhaustedError) is False и backoff не выполняется

Scenario: Shadow не режет
  Given enforcement=shadow
  Then запрос уходит, событие would_exhaust пишется один раз на ось
```

## 7. I13 и его ратификация

**I13.** «Бюджет хода соблюдается; исчерпание ⇒ терминальный писатель, не тихий обрыв и не
проза без доказательств». Тест `tests/invariants/test_i13_turn_budget.py` проверяет
**продовую** траекторию, а не модель:

| Точка | Файл:строка | Мутация, которая обязана покраснить тест |
|---|---|---|
| `pre_send_gate()` в `_llm_generate_once` | `agents/harness.py` | удалить вызов |
| `pre_send_gate()` в `_stream_once` | `agents/harness.py` | удалить вызов |
| `except BudgetExhaustedError` → state | `orchestration/node_runtime.py` | убрать ветку |
| ребро `route_after_worker` | `orchestration/nodes.py` | убрать ранний `return` |
| терминальный рендер `formatter_node` | `orchestration/nodes.py` | убрать раннюю ветку |

Ратифицирован в этом же PR: `tests/invariants/ratchet.json` содержит `I13`; снятие набора —
ослабление гейта (I12).

**Мутации выполнены в scratch-ветке (не коммитились), 5/5 RED:** снятие `pre_send_gate()` на
generate-пути, снятие его на stream-пути, удаление `except BudgetExhaustedError` в `node_runtime`,
отключение раннего выхода `route_after_worker`, отключение терминальной ветки `formatter_node`
— каждый вариант покраснил ровно свой тест модуля. Декоративных точек в I13 нет.

## 8. Открытые вопросы

**решено (Wave 24, 2026-11-19): перехват — в узле, решение — на ребре, стоп — в Harness.**
Альтернатива «решать только на ребре» отклонена: ребро не отменяет уже потраченный вызов.
**решено:** `enforcement` без дефолта в схеме (отсутствие — ошибка конфигурации, не «тихий off»).
**решено:** бюджет читает `attempts`, стоимость — сумма usage-сэмплов (нижняя граница); это
записано в docstring `meter_from_collector`, а не «исправлено» выдуманной ценой.
