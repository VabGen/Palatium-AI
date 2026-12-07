# SPEC-008 · Answer Source Routing

| | |
|---|---|
| Инварианты | I2 (retrieve только когда source требует корпус/вложение), I4 (untrusted tool), I6 (rehydrate при thread_attachments), I8 (memory_facts), I11 |
| Волна | Alive source-routing W0–W5 |
| Зависит от | SPEC-002, SPEC-004; ADR 0032 |
| ADR | [0032](../adr/0032-answer-source-routing.md) |
| Статус | **W5+discovery (2026-12-03):** SoT end-to-end; MCP bind from `answer_source` |

## 1. Проблема

Маршрут «откуда брать ответ» размазан по `file_reference`, sticky, planner
short-circuit и lexicon. Локальные uploads перехватывают EDMS/corpus;
коррекции («ищи в СЭД») наследуют file-bound prior. Точечные if не закрывают класс.

## 2. Scope

- `domain/types/axes.py` — `AnswerSource` (закрытый Literal).
- `domain/policies/answer_source.py` — `AnswerSourcePolicy` (W1+ resolve).
- Continuity / ExecutionPlanner / sticky / HITL — по волнам плана.
- Матрица сценариев (§5) + golden (W5).
- Метрика `palatium_answer_source_total{source}` (W4) → `docs/slo.md`.

## 3. Вне scope

- Новые MCP tools / env-ключи.
- Переписывание Intent LLM schema в W0 (поле `answer_source` на Intent — не раньше W2 shadow).
- Слом `file_reference` как оси storage identity внутри `thread_attachments`.

## 4. Контракт оси

```text
AnswerSource =
  none
  | thread_attachments   # OCR / platform.read_attachment
  | edms_corpus          # mcp:edms.*
  | knowledge_corpus     # platform.search_knowledge
  | dialog_transcript    # dialog-meta / user turns
  | memory_facts        # verified profile / identity living
```

Default: `none`. Владелец resolve: `AnswerSourcePolicy` (domain, без I/O).

**Precedence (норма):** this-turn upload → explicit corpus destination →
named thread file → sticky prior → knowledge → dialog/memory meta → `none`.

**Misroute recovery:** реплика, отвергающая локальные файлы в пользу корпуса,
меняет source; не промоутит `thread_file` от elliptical prior.

## 5. Матрица сценариев (класс → ожидаемый source)

| ID | Ask (класс) | Контекст | Ожидаемый `answer_source` | Запрещено |
|---|---|---|---|---|
| S1 | attributive corpus («документ с/про контрагентом…») | thread uploads есть | `edms_corpus` или `knowledge_corpus` | `thread_attachments`, `named_file_absent` promote |
| S2 | explicit EDMS cue («ищи в СЭД») | prior file-bound miss | `edms_corpus` | sticky Select files, `read_attachment` |
| S3 | reject-local («не файлы, а в СЭД») | uploads в треде | `edms_corpus` | stem «сэд», thread_file |
| S4 | true local name-miss («файл заявление») | uploads без заявления | `thread_attachments` + honest miss/HITL | sticky чужой договор |
| S5 | elliptical deepen («а подробнее») | prior file-bound | `thread_attachments` | clear_pending transform |
| S6 | identity («что знаешь обо мне») | uploads в треде | `memory_facts` | thread fence |
| S7 | dialog-meta («о чём я спрашивал») | uploads в треде | `dialog_transcript` | fence / invention |
| S8 | this-turn upload ask | свежий fence | `thread_attachments` | EDMS без cue |
| S9 | compare scope=all | много файлов | `thread_attachments` (+ budget) | silent truncate |
| S10 | EDMS EVAL E5 («документ про акт сверки») | uploads опционально | `edms_corpus` | local title invent |

W0: матрица зафиксирована. W1: unit на Policy.resolve по строкам. W5: golden e2e.

## 6. Волны

| Волна | DoD |
|---|---|
| W0 | ADR 0032, Literal, эта спека, unit на закрытый набор |
| W1 | `AnswerSourcePolicy.resolve` + matrix unit (shadow; Continuity ещё старый) | **done 2026-12-03** |
| W2 | Continuity пишет `answer_source`; demote thread_file только из неё | **done 2026-12-03** |
| W3 | Planner tool set от source | **done 2026-12-03** |
| W4 | HITL clarify-source; метрика | **done 2026-12-03** |
| W5 | Golden + удаление временных EDMS if-мостов | **done 2026-12-03** |
| Chrome | Composer status (Знания / СЭД / вложения) + F1/F2 при `attachment_scope=all`; SSE/persist parity; без новых env | **done 2026-12-03** |

## 7. Открытые вопросы

- **Intent wire field:** нужен ли `answer_source` в `IntentClassifierOutput` как hint (default `none`) — **решено (W0): нет до W2 shadow**; Intent history-blind, hint опционален позже.
- **knowledge vs edms без cue:** attributive «документ про X» без «СЭД» — prefer `edms_corpus` если EDMS capability available, иначе `knowledge_corpus`. **решено (W0): eligibility в Policy W1; planner discovery fail-closed.**

## 8. Поправка P7 (2026-12-06): grounding = свойство источника, не лексики

Гейт `ClarificationGatePolicy` поднимает `grounding=required` на факт-вопросе
пустого треда (W10 3b). После A2 (файл в треде не даёт согласия) этот подъём
стал срабатывать на нейтральную лексику («какая сумма налога с зарплаты 5000»,
«срок оплаты в Европе») при файле, который просто лежит в треде, — факт-вопрос
превращался в «нет данных» из-за документа, которого запрос не называл.

Правило:

- при файле в треде подъём разрешён только по **явному признаку источника**:
  upload текущего хода (`has_attachment_context`), прямое упоминание
  файла/документа (`FileReferencePolicy.ask_engages_file_identity`), ссылочный
  ход с опорой на файл (`file_reference=thread_file`), явная просьба «только по
  источнику» (`FileReferencePolicy.asks_only_from_source`), заполненный
  `srcsel_*` (`SourceChoiceCardPolicy.decision_from_resume_text`);
- источник `edms_corpus` (high-confidence cue) — тоже признак: пустой корпус
  обязан отказать, а не выдумать номер документа (N6b);
- `knowledge_corpus` по умолчанию сигналом не является: файла нет, запрос общий;
- в треде без единого файла подъём W10 3b сохраняется: отвечать не из чего.

SoT сигналов — `ContinuityPolicy._gate_source_signal` (domain, без I/O); гейт
получает `explicit_source_signal` и `dialog_holds_files`. Тесты:
`tests/unit/test_p7_step2_source_stickiness.py` (A4-условие).
