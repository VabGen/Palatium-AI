# Аудит ратификации инвариантов I1–I12 + I13 (2026-11-19)

Основание: закон `000-answer-constitution.mdc`, правило `077-quality-gates.mdc`,
`tests/invariants/ratchet.json`. Вопрос, на который отвечает документ: **ратифицированный
инвариант — это работающий гейт или зелёная строка?** К моменту аудита все 12 были
блокирующими и зелёными, при этом runtime-принуждение бюджетов (SPEC-007) отсутствовало —
то есть «зелено» могло означать «тест проверяет модель, а не продовую траекторию».

## Метод

1. Для каждого `I` взят его модуль (`tests/invariants/test_iN_*.py`) и **продовая точка**,
   которую нельзя обойти: конструктор домена, селектор ребра или сканер `src/`.
2. Продовый guard **временно отключён** (scratch-копия файла, без ветки и без коммита),
   затем прогнан модуль инварианта.
3. Если модуль остался зелёным — инвариант декоративный и снимается с ратификации.
4. Файл восстановлен; восстановление проверено повторным зелёным прогоном.

Все мутации — по одной правке в одном файле, никаких «правок тестов под мутацию».

## Таблица

| I | Тест | Продовая точка, которую нельзя обойти (file:line) | Мутация | Тест покраснел? |
|---|---|---|---|---|
| I1 | `test_i1_success_requires_findings.py` | `domain/agents/evidence.py:157` (`WorkerResult._fail_closed`), достигается живым путём `orchestration/agent_bridge.py:615` (`worker_result=_measured_worker_result(parsed)`) из `orchestration/nodes.py:1042` | `success` без findings разрешён | **да** (1 failed) |
| I2 | `test_i2_grounding_requires_evidence.py` | `orchestration/selectors.py:468` (`decide_after_worker`) | функция всегда возвращает `answer` | **да** (1 failed) |
| I3 | `test_i3_quotes_are_verbatim.py` | `application/services/evidence_verifier.py:100` (`verify_quotes`) | `matched = True` вместо сверки с текстом | **да** (2 failed) |
| I4 | `test_i4_user_role_is_user_words.py` | `domain/dialog/messages.py:76` (`Message._role_matches_origin`); legacy-история приходит через `domain/dialog/history.py::_to_message`, т.е. тем же конструктором | снят запрет `role=user` для служебных `origin` | **да** (1 failed) |
| I5 | `test_i5_no_mid_message_truncation.py` | `application/services/context_builder.py:79` (`clear_tool_results`) | старый tool-результат больше не заменяется заглушкой | **да** (1 failed) |
| I6 | `test_i6_rehydrate_is_mandatory.py` | `domain/policies/attachment_stickiness.py:90` (`decide_rehydrate` — ось `grounding` отсутствует), вызов `orchestration/nodes.py:232` | (a) возвращён литерал `grounding_required_skip_rehydrate`; (b) возвращён параметр `grounding` в `decide_rehydrate` | **да** в обоих случаях |
| I7 | `test_i7_no_file_blame_without_measurement.py` | сканер строковых констант `src/**`; пользовательский отказ — `domain/policies/grounding.py:78` (`required_empty_clarification`: «нет данных в доступных источниках», а не диагноз файла) | в модуль без измерения добавлена строка «файл пуст» | **да** (1 failed) |
| I8 | `test_i8_user_facts_come_from_the_facts_store.py` | `application/services/memory_recall.py:51` (`load_profile` — только `list_entries`, без LLM) | в сигнатуру добавлен `llm` | **да** (1 failed) |
| I9 | `test_i9_structured_outputs_are_strict.py` | `domain/llm/models.py:16` (`LLMResponseFormat`), AST-скан call-site | `json_object` возвращён в `Literal` | **да** (1 failed) |
| I10 | `test_i10_critic_blocks_on_medium.py` | `domain/policies/critic_verdict.py:48` (`blocks_answer`) | `blocks_answer` всегда `False` | **да** (2 failed) |
| I11 | `test_i11_single_writer.py` | `application/agents/formatter/config.py:15` (`allowed_tools=()`), `orchestration/policy.py:132` (`validate_policy`) | (a) formatter получил инструмент; (b) `validate_policy` перестал отклонять | **да** в обоих случаях (b — только после усиления, см. ниже) |
| I12 | `test_i12_gates_are_not_weakened.py` | `.pre-commit-config.yaml:91,124` (вызов ratchet), `.github/workflows/invariants.yml` | (a) ratchet отключён от pre-commit; (b) в модуль инварианта добавлен `pytest.mark.skip` | **да** в обоих случаях |

Итог: **12/12 инвариантов ловят свою мутацию; ни один не снят с ратификации.** Декоративных
гейтов не найдено — кроме одного, который оказался декоративным *в границах своего модуля* и был
усилен, а не снят (см. ниже).

## Найдено и закрыто в этом же PR

1. **I11: `validate_policy`-no-op не ловился.** Первый прогон дал `GREEN`: модуль проверял
   только, что *отгруженная* таблица валидна, а `validate_policy`, возвращающий `None`
   всегда, этому не противоречит. Мутацию ловил лишь `tests/contract/test_policy_fail_fast.py`,
   которого в строке ратчета нет (ратчет запускает только `tests/invariants/test_iN_*.py`).
   Исправление — отрицательный кейс в самом инварианте
   (`test_the_validator_actually_rejects_a_broken_table`): та же таблица с
   `knowledge_request.writer="formatter"` обязана быть отклонена с упоминанием I11.
   Это усиление, не ослабление: набор ратифицированных инвариантов не менялся.
2. **I6: лексический гейт ловил только старое имя.** Мутация «вернуть ось `grounding` в
   `decide_rehydrate`» (то есть ту же дверь под другим именем) сначала проходила мимо:
   скан ищет литерал `grounding_required_skip_rehydrate`. Добавлен
   `test_the_rehydrate_decision_has_no_grounding_axis`: сигнатура решения не должна видеть
   режим grounding. Проверено мутацией — краснеет.

## Честные границы (не декоративность, но и не полнота)

- **Ратчет запускает только `tests/invariants`.** Мутационная защита живёт там же, поэтому в
  строке ратчета нет контрактных и golden-тестов. Это by design (`check_invariant_ratchet.py`
  §«One owner per file»), но означает: ослабление `tests/contract` ратчет не заметит.
  Контракты держит отдельный гейт CI (`uv run pytest tests/contract -q` в `ci_quality.py`).
- **I1: guard срабатывает там, где evidence измерен.** Когда `_measured_worker_result`
  возвращает `None` (нет тела вложения), `WorkerResult` не конструируется — success не
  «проверен», а просто не о чём. Это не дыра в валидаторе, а граница измерения: такие ходы
  считает метрика `palatium_worker_evidence_total{outcome="missing"}` (SLO-B1), и она
  именует их, а не блокирует. Записано в SLO-B1 как «counted, not re-graded».
- **I7: «допустимое основание» — имя, а не измерение.** Тест разрешает строку-обвинение в
  модуле, где встречается `chars_read`; такого поля в коде нет (измерение — `Coverage`
  из SPEC-001). Сейчас правило не нарушается (строк-обвинений в `src/` нет), но эвристика
  может дать ложное срабатывание на легитимном тексте. Кандидат на гигиену: привязать
  исключение к `units_total == 0`, а не к имени поля. Ослаблением это не является —
  сканер строже нормы.
- **I4: рантайм-события пока не считаются.** Санация продовой истории — шаг выкатки
  (`scripts/clean_thread_history.py`, SPEC-003 §11 Q2); до её прогона «0 нарушений» — это
  ноль *построенных* сообщений, а не ноль прочитанных из БД. Записано в SLO-B4.

## Что это меняет для SPEC-007

Ратификация не декоративная: бюджеты (I13) можно ставить в один ряд с I1–I12, потому что
каждый существующий инвариант проверен мутацией, а не только зелёным прогоном. Обратное тоже
верно: **новый инвариант без мутационной проверки не ратифицируется** — I13 в SPEC-007 обязан
прийти вместе с тестом, который краснеет при отключённом guard'е (иначе он повторит I11b до
усиления).

### I13 (2026-11-19, SPEC-007) — проверено, 5/5 RED

Мутации в scratch-копии (не коммитились), каждая прогонялась против
`tests/invariants/test_i13_turn_budget.py`:

| Мутация | Точка | Тест | Результат |
|---|---|---|---|
| `pre_send_gate()` → `None` (generate) | `agents/harness.py::_llm_generate_once` | `test_the_generate_path_refuses_before_the_provider_is_touched` | RED |
| `pre_send_gate()` → `None` (stream) | `agents/harness.py::_stream_once` | `test_the_stream_path_refuses_before_the_first_token` | RED |
| `except BudgetExhaustedError` → чужой тип | `orchestration/node_runtime.py::run_logged_node` | `test_the_node_runtime_turns_the_stop_into_state_not_into_a_crash` | RED |
| проверка флага в `route_after_worker` отключена | `orchestration/nodes.py` | `test_the_router_never_continues_a_spent_turn` | RED |
| терминальная ветка formatter'а отключена | `orchestration/nodes.py::_terminal_formatter_result` | `test_the_formatter_renders_the_terminal_answer_without_a_model` | RED |

Вывод: I13 ратифицирован обоснованно; декоративных точек в нём нет.
