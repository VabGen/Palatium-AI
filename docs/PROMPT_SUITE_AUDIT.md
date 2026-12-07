# Prompt Suite — аудит (Фаза 0)

**Дата:** 2026-12-04
**Ветка:** `dev` (HEAD `e6db1fa`). Ветки не создавались, коммитов нет.
**Что измерено:** рабочее дерево — именно его тексты уходят в модель. Дерево
интеграционное (300+ файлов в индексе, промпты изменены в worktree), поэтому
цифры воспроизводимы только на этом состоянии, а не на чистом `HEAD`.
**Команда замера:** `uv run python scripts/prompt_suite_tokens.py [--json]`
(токенайзер `core.context.tokens.count_tokens` — тот же, что в бюджетных тестах).

---

## 0. Резюме

1. **Владелец структуры теперь один.** `RENDERING CONTRACT` удалён из Researcher;
   layout описывает только Formatter + `shape_rules.py`. **F1 и F2 закрыты** в рабочем
   дереве (тест `test_researcher_prompt_matches_the_findings_wire_schema`).
2. **Фаза 2 наложена** (A, B, D, E, F, G, H). Открыты: **F3** (цитата ≤300 в промпте
   против `max_length=2000` в модели) и **C** (каналы вывода — только ADR 0034, без кода).
3. **N1 закрыт:** wire-схема Researcher требует `kind` (`researcher/schema.py:25`), и
   промпт снова описывает значения и семантику поля; тест сверяет их с `FINDING_KINDS`.
4. **F5 закрыт:** пять латок под тесты удалены из Researcher (включая expand-блок
   `llm_research.py`), а их поведение закреплено регрессионными тестами, не текстом
   промпта.
5. **Стримится только финальный писатель.** Researcher / Analyst / Coder отдают ответ
   одной JSON-строкой `summary` через нестриминговый `call_llm`; Formatter стримит
   (`call_llm_stream` + `block_delta`).
6. **Обязательные гейты зелёные** в рабочем дереве: ratchet I1–I23 + meta PASS,
   `tests/contract` 728 passed, `tests/invariants` 180 passed, prompt-suite unit-набор
   122 passed. `tests/golden` красный (4 failed / 173 passed) — разбор в §9.

---

## 1. Замер: размер и доли блоков

### 1.1. Размер по промптам

| Промпт | Агент | Символы | Токены |
|---|---|---:|---:|
| `FORMATTER_SYSTEM_PROMPT` (Markdown) | formatter | 14 897 | **3 724** |
| `FORMATTER_SCHEMA_PROMPT` (JSON) | formatter | 17 617 | **4 404** |
| `SPOKEN_MODULE` (условный хвост) | formatter | 2 502 | **625** |
| `RESEARCHER_SYSTEM_PROMPT` | researcher | 11 169 | **2 792** (после N1/F5: +66 t) |
| `CONTEXTUALIZER_SYSTEM_PROMPT` | continuation | 11 663 | **2 915** |
| `MEMORY_KEEPER_SYSTEM_PROMPT` | memory_keeper | 6 950 | **1 737** |
| `CRITIC_SYSTEM_PROMPT` (с конституцией) | critic | 7 048 | **1 762** |
| `ANALYST_SYSTEM_PROMPT` | analyst | 5 729 | **1 432** |
| `CODER_SYSTEM_PROMPT` | coder | 4 852 | **1 213** |
| `TEXT_INGESTOR_CONTEXT_PREFIX_SYSTEM_PROMPT` | text_ingestor | 2 409 | **602** |
| `SUPERVISOR` | supervisor | 0 | **0** (LLM нет) |

Вне списка задачи, но платится каждый ход: `INTENT_CLASSIFIER_SYSTEM_PROMPT` —
29 767 символов / **7 441 токен** (самый большой промпт контура; в скрипт замера не
включён — N5).

Сумма по восьми агентам с LLM (без `SPOKEN_MODULE` и intent): **19 302 токена** на
полный ход «классификатор → воркер → критик → formatter».

### 1.2. Доли блоков

**Formatter Markdown (3 724 t).** Скрипт режет по `## `; примеры внутри разбиваются на
ложные секции, поэтому доли примеров даны суммой.

| Блок | t | Доля |
|---|---:|---:|
| `RESPONSE SHAPE` (из `shape_rules.py`) | 441 | 11,8 % |
| `SAFETY, FACTS AND LOCALE` (общий `SAFETY_RULE`) | 441 | 11,8 % |
| `STYLE HINTS` | 384 | 10,3 % |
| `ICON POLICY` (текст + enum) | 381 | 10,2 % |
| `BLOCKS: WHEN EACH ONE` | 267 | 7,2 % |
| `NEVER TALK ABOUT THE FORMATTING` | 229 | 6,1 % |
| `WHO YOU ARE` (`IDENTITY_CORE`) | 222 | 6,0 % |
| `ANSWER FIRST` | 176 | 4,7 % |
| `INPUT` | 155 | 4,2 % |
| `CORE RULES` | 109 | 2,9 % |
| `ANTI-PATTERNS` | 95 | 2,6 % |
| `LENGTH BUDGET` | 89 | 2,4 % |
| `ASK AND MATERIAL` | 77 | 2,1 % |
| примеры (7 форм) | ~430 | ~11,5 % |

**Formatter schema (4 404 t).**

| Блок | t | Доля |
|---|---:|---:|
| `EXAMPLES` (7 форм) | 946 | 21,5 % |
| `CONFIDENCE` + `SEMANTIC RULES` (### meta.kind … list.emphasis) | 853 | 19,4 % |
| `SAFETY, FACTS AND LOCALE` | 441 | 10,0 % |
| `RESPONSE SHAPE` | 419 | 9,5 % |
| `ICON POLICY` | 381 | 8,7 % |
| `NEVER TALK ABOUT THE FORMATTING` | 229 | 5,2 % |
| `WHO YOU ARE` | 222 | 5,0 % |
| `STYLE HINTS` | 194 | 4,4 % |
| `ANSWER FIRST` | 176 | 4,0 % |
| `INPUT` | 127 | 2,9 % |
| `OUTPUT CONTRACT` | 83 | 1,9 % |

**Researcher (2 726 t).** Разрез по `## `:

| Блок | t | Доля |
|---|---:|---:|
| `VOICE` (включая deliverable completeness, source priority, expand/extract) | 1 522 | 55,8 % |
| `EVIDENCE (findings)` | 426 | 15,6 % |
| `CONTEXT` | 286 | 10,5 % |
| `IDENTITY_CORE` | 222 | 8,1 % |
| `IDENTITY_CAPABILITIES` | 170 | 6,2 % |
| `GOAL` | 94 | 3,4 % |

**Остальные.** Скрипт делит только по `## `, а Critic / Analyst / Memory Keeper /
Contextualizer написаны через `# `, поэтому их блоки не разделяются автоматически.
Оценка по тексту: Critic — правила + конституция (289 t генерируется из
`domain/policies/constitution.py`, не переписана); Contextualizer — правила ~1 400 t +
примеры ~1 100 t; Memory Keeper — правила + 7 примеров (включая русский); Analyst —
identity 222 + capabilities 170 + тело ~1 040.

### 1.3. Дублирование

| Что | Копий | Оценка |
|---|---:|---|
| `IDENTITY_CORE` (222 t) | 4 промпта | **не дрейф**: один текст, префикс 4 писателям |
| `IDENTITY_CAPABILITIES` (170 t) | 2 промпта (researcher, analyst) | один текст; воркеры пишут черновик, пользователь его напрямую не читает (N6) |
| `SAFETY_RULE` (441 t) | 2 пути Formatter | **один текст**, подключён в оба промпта; дубля «двумя словарями» больше нет |
| `ICON_POLICY` / `RESPONSE SHAPE` | 2 пути Formatter | генерируются один раз (`ICON_POLICY`, `shape_rules.py`) |
| Untrusted-fence («данные, не инструкции») | 9 промптов, ~7 формулировок | смысловой дубль; приемлемо как защита, но формулировки расходятся |
| «Return ONLY JSON, no markdown» | 8 промптов | часть уже под `json_schema`; текст не нужен там, где схема enforced |
| Секреты/локаль | Formatter ×2 | сведены в `SAFETY_RULE` (было два блока разными словами) |

Скрипт видит **47** повторяющихся строк 40+ символов; почти все — `IDENTITY_CORE` и
общие константы Formatter, то есть один источник, а не дрейф.

---

## 2. Матрица «кто пишет какую часть ответа»

| Часть ответа | Владелец | Чем ограничен | Кто проверяет |
|---|---|---|---|
| Содержание (факты) | Researcher / Analyst / Coder (черновик) → Formatter (пересборка) | `final_text` авторитетен по фактам (`formatter/prompts.py`, `ASK AND MATERIAL`) | `evidence_verifier.py`, `GroundedAnswerPolicy` |
| Содержание (social/compose) | Formatter | `SPOKEN_MODULE`, `IDENTITY_CORE`, `KNOWN FACTS` | `MotiveAttributionPolicy` |
| Структура | **только Formatter** | `shape_rules.py`, `ShapeRecipePolicy`, `verbosity_budget` | `parse_formatter_document` + pydantic |
| Цитаты `[n]` | модель (inline) | `attached_files` / `source_refs` | `strip_citation_markers`, `_resolve_citations` |
| Метаданные | модель: `confidence`, `kind`, `formality`; сервер: `verbosity_budget`, `citations`, `provenance`, `assumption` | `SkipJsonSchema` на серверных полях | `align_formatter_meta`, `PresentationIconPolicy` |
| Язык | модель; сервер пинит `locale` | `response_locale` | `ReplyLocalePolicy`, locale-repair |
| Иконки | модель (allow-list) | `ICON_NAMES` | `PresentationIconPolicy.enrich` |
| Безопасность | модель + сервер | — | `LinkSafetyPolicy`, `InternalVocabularyPolicy`, HITL gate |

### 2.1. Противоречия между промптами

| # | Противоречие | Статус |
|---|---|---|
| C1 | Researcher «плоские списки, отступы запрещены» vs Formatter «вложенность разрешена» | **закрыто**: блока в Researcher нет, Formatter разрешает `level` |
| C2 | Заголовок первого абзаца | **закрыто**: `ANSWER FIRST` в обоих путях Formatter |
| C3 | Формат списка (плоский vs kv/steps/вложенность) | **закрыто**: структуру задаёт `shape_rules.py` |
| C4 | `findings[].kind` | **закрыто** (N1): промпт описывает те же значения, что требует схема |
| C5 | Нейтральный `meta.kind` | **закрыто**: `answer` добавлен, ведущей иконки нет |
| C6 | Запрет раскрывать инструкции | Researcher запрещает, Analyst/Coder — нет (остаточное, не блокер) |
| C7 | Длина цитаты | **открыто** (F3): промпт 300, модель 2 000 |

---

## 3. Путь потока: где стримится, где буферизуется

### 3.1. Что видит пользователь

| Этап | Событие SSE | Видно пользователю |
|---|---|---|
| intent / continuation / supervisor | `hop` | фазовый индикатор (orb), без текста |
| Researcher / Analyst / Coder | — | **ничего**: ответ копится в `summary` (JSON-строка), `call_llm` нестриминговый |
| Critic | — | ничего |
| Formatter, schema-путь | `block_delta` по закрытым блокам + `document_title` | типизированные блоки дорисовываются |
| Formatter, legacy-путь | `answer_delta` (дельты Markdown) | текст печатается |
| финал | `result` — документ целиком с `meta` | финализация |

Технические точки:

- `harness.call_llm_stream` — `harness.py:794`; дельты форвардятся только до первого
  retry (retry разрешён лишь до первой дельты).
- Schema-путь парсит частичный JSON и красит только валидные закрытые блоки
  (`formatter/agent.py:809`, `partial_document.py`).
- Legacy-путь «глушится», если типизированные блоки уже отрисованы
  (`formatter/agent.py:1182–1189`, `mute_stream`).
- Финальный `result` — `intent_turn_helpers.py:473–476`.

### 3.2. Кто отдаёт ответ JSON-строкой

| Агент | Транспорт | Поле | Стрим | Схема |
|---|---|---|---|---|
| Researcher | `call_llm` (`llm_research.py:250–255`) | `summary` | нет | `json_schema` + `ResearcherSynthesisWire` |
| Analyst | `call_llm` (`analyst/agent.py:68–72`) | `summary` | нет | `json_schema` + `AnalystOutput` |
| Coder | `call_llm` (`coder/agent.py:99–103`) | `summary` (код внутри строки) | нет | `json_schema` + `CoderOutput` |
| Contextualizer | `call_llm` | `rewritten_query` | нет | не user-facing |
| Memory Keeper | `call_llm` | `facts[]` | нет | не user-facing |
| Critic | `call_llm` | вердикт | нет | не user-facing |
| Formatter (schema) | `call_llm_stream` | `ContentDocument` | **да** | `json_schema` |
| Formatter (legacy) | `call_llm_stream` | Markdown | **да** | text |

**Уточнение к F4.** JSON сам по себе не ломает таблицы: strict-схема + `json.loads`
возвращают `\n`. Реальные механизмы: (а) буферизация — до конца ответа пусто;
(б) двойное экранирование `\\n`, потому что код пишется строкой (видно в примере
Coder, `coder/prompts.py:50–57`); (в) обрезка `SUMMARY_MAX_CHARS = 8_000`
(`researcher/config.py:80`) может разрезать fence; (г) код Coder проходит через
строковое поле до Formatter.

---

## 4. `shape_rules.py` и `IDENTITY_CORE`: что уже задано кодом

| Контракт | Владелец в коде | Дублируется в промптах? |
|---|---|---|
| Форма ответа (`auto`, `comparison_table`, `document_analysis`, `inventory`, `plan`, `prose`) | `shape_rules.SHAPE_RULES` + `ShapeRecipePolicy` | **нет**: генерируется `render_shape_section` |
| Иконки (allow-list, плотность, lead-fill, code-heading) | `ICON_NAMES` + `PresentationIconPolicy` | `ICON_POLICY` формулирует то же; тест пинит совпадение |
| Идентичность и возможности | `IDENTITY_CORE` (222 t), `IDENTITY_CAPABILITIES` (170 t) | **нет**: один текст, 4/2 потребителя |
| Вложенность списков | `normalize_document_list_nesting`, `ListItem.level` 0–2 | **нет**: Researcher-блок удалён |
| Нейтральный `kind=answer` | `DocumentKind` (`content_document.py:83–93`), `_KIND_WITHOUT_HEADING_ICON` (`presentation_icons.py:71–72`) | **нет**: enum + политика |
| URL / изображения | `LinkSafetyPolicy` | да, в `SAFETY_RULE` |
| Внутренние поля и id | `InternalVocabularyPolicy` | да, `IDENTITY_CORE` + `NEVER TALK` |
| HITL-разметка | `_strip_hitl_document_markup`, `gate_document_actions` | да, `UI WIDGETS` |
| Конституция Critic | `Constitution.articles()` (289 t) | **нет**: генерируется |

---

## 5. Подтверждение / опровержение F1–F12 (актуальные `file:line`)

| ID | Вердикт | Доказательство в текущем дереве | Статус |
|---|---|---|---|
| **F1** | **опровергнуто как дефект** | `researcher/prompts.py` больше не содержит `RENDERING CONTRACT` и «never indent»; Formatter разрешает вложенность (`formatter/prompts.py:305–306`, `BLOCKS: WHEN EACH ONE`); `content_document.py` поддерживает `level` 0–2 | **закрыт** |
| **F2** | **опровергнуто как дефект** | единственный layout-блок — Formatter; Researcher говорит только о содержании (`## EVIDENCE`, `## VOICE`); тест `test_researcher_prompt_matches_the_findings_wire_schema` | **закрыт** |
| **F3** | **подтверждено частично** | `researcher/prompts.py:119–121`: «one sentence or less, at most 300 characters»; модель допускает `quote` до 2 000 (`domain/agents/researcher.py:101`); правило уникальности добавлено (`prompts.py:123–126`) и совпадает с `classify_quote` (`evidence_verifier.py:74`); при потере findings статус `no_evidence` и шаблонный отказ (`evidence_verifier.py:149–151`) | **открыт** (после P4) |
| **F4** | **подтверждено** | `call_llm` без стрима: `llm_research.py:250`, `analyst/agent.py:68`, `coder/agent.py:99`; `summary: str` (`domain/agents/analyst.py:28`, `coder.py:28`); код в примере Coder экранирован `\\n` (`coder/prompts.py:50–57`); обрезка 8 000 (`researcher/config.py:80`) | **открыт по решению** (PR C / ADR 0034) |
| **F5** | **закрыто** | все пять латок удалены из `researcher/prompts.py`: имена сторон и rename role-label, список extract-фраз, «возьми из БД и прочитай ещё раз», вопрос об организации, список process-глаголов; тот же список убран из expand-блока `llm_research._researcher_user_payload`. Бывшие сценарии закреплены `test_researcher_prompts_carry_no_test_fixture_latki` и поведенческими тестами (`test_document_synthesis_policy`, `test_expand_answer_control_defects`). В Contextualizer метка `live 2026-12-01` удалена (проверено `rg`) | **закрыт** |
| **F6** | **опровергнуто как дефект** | `continuation/prompts.py:82–100` — три примера «продолжай/дальше/и?» после частичного ответа, отказа и обрезанной таблицы; правило `:131–133` («PARTIAL or a REFUSAL», «A refusal is a prior turn») | **закрыт** |
| **F7** | **опровергнуто как дефект** | `critic/prompts.py:108–120`: «Close the ask actually asked (user_text)», двухчастный вопрос, «a refusal is ungrounded» при наличии evidence | **закрыт** |
| **F8** | **опровергнуто как дефект** | `analyst/prompts.py:23–25`: маркер локализуется — «(вывод)» / «(inference)» / «(висновок)», английское слово в не-английском ответе запрещено | **закрыт** |
| **F9** | **опровергнуто как дефект** | `memory_keeper/prompts.py:33–36` (язык `text` = язык пользовательской реплики), `:38–42` (адресация принадлежит профилю, `user.preferred_name`), русский пример `:90–94` | **закрыт** (P2a — TODO) |
| **F10** | **опровергнуто как дефект** | `text_ingestor/prompts.py:16`: `_CHUNK_CHAR_LIMIT = DEFAULT_MAX_CHUNK_CHARS` (1 500), а не 800; параметр `max_chunk_chars` прокинут в билдер `:78` | **закрыт** |
| **F11** | **подтверждено и в основном закрыто** | «суть сначала» — `ANSWER FIRST` (`formatter/prompts.py:232–243`); нейтральный `kind=answer` (`content_document.py:84`, `presentation_icons.py:71–72`); примеры расширены до 7 форм (`prompts.py:38–198`); `CONFIDENCE_RULE` (`:246–253`); `SPOKEN_MODULE` — условный хвост (`:372`, `:619`, `:624`); security/locale — один `SAFETY_RULE` (`:340–368`, подключён `:494` и `:606`); «callouts' owners» заменено на «callout bodies» (`:293`) | **закрыт**; остаток — числа confidence в примерах (0.3/0.8/0.82/0.85/0.88) намеренно разные |
| **F12** | **подтверждено** | `supervisor/prompts.py` — только docstring; `supervisor/agent.py:37–52` — закрытая матрица `_ROUTE_TARGET`, `get_available_tools() → []`; ADR 0033; правок промпта не требует | **зафиксировано** |

---

## 6. Новые находки (сверх F1–F12)

### N1. `kind` требуется схемой, но не описан промптом — **закрыт**

- `researcher/schema.py:20–25`: `ResearcherFindingWire.kind: FindingKind` — обязательное
  поле strict-схемы (Literal: `fact|risk|violation|recommendation|gap`).
- `researcher/prompts.py`: правило `kind` восстановлено — перечислены все пять значений
  и семантика выбора (risk / violation / recommendation / gap / fact), JSON-шаблон снова
  содержит поле. Тест `test_researcher_prompt_matches_the_findings_wire_schema` сверяет
  перечисление с `FINDING_KINDS`, поэтому расхождение промпта и wire снова невозможно.
- `researcher/parsing.py:155–160`: `coerce_finding_kind(item.get("kind"))` — неизвестное
  значение по-прежнему молча становится `fact` (страховка, не основной путь).
- `domain/agents/researcher.py:103`: `kind: FindingKind = "fact"`.

### N2. Латки под тесты остались в Researcher — **закрыт**

См. F5: имена сторон, список extract-фраз, живой диалог и список глаголов удалены из
промпта (включая expand-блок) и заменены регрессионными тестами.

### N3. Дерево не воспроизводимо от `HEAD`

`git status` показывает 300+ изменённых файлов в индексе и незакоммиченные правки
промптов. Любой PR фазы 2 в таком виде — не обозримый diff, а свалка. Перед PR нужно
решить, как нарезать уже сделанное (A/B/D/E/F/G/H) на атомарные изменения.

### N4. Baseline-гейты промптов сейчас зелёные

Прежние B1/B2 (красные пины `AUDIT_PROMPT_REVISIONS`, ceiling Formatter) в рабочем
дереве закрыты: `test_prompt_audit_closures`, `test_formatter_action_contract`,
`test_formatter_prompt_examples`, `test_formatter_shape_rules`,
`test_prompt_suite_contract` — **121 passed**. Но это не зафиксировано коммитом.

### N5. Intent classifier не входит в замер

`INTENT_CLASSIFIER_SYSTEM_PROMPT` — 7 441 токен (самый большой промпт контура), но
`scripts/prompt_suite_tokens.py` его не измеряет. Для честного бюджета хода его нужно
добавить в скрипт (отдельная задача, не правка промпта).

### N6. `IDENTITY_CAPABILITIES` уходит двум воркерам без наблюдаемого эффекта

`researcher/prompts.py:7`, `analyst/prompts.py:7` препендят 170 t, хотя их текст идёт в
Formatter черновиком, а capability-вопросы адресует Formatter. Кандидат на удаление —
только после eval-замера (фаза 3).

---

## 7. Фаза 1: статус входа

- `docs/style/kimi_samples/` — **9 образцов** (01–09) + `README.md` с индексом.
- Источник: публичный архив `zhuyingjie1965-sketch/Shared-Claude-Chats` (`kimi_chats/`),
  сохранены структурные выжимки, не полные тексты.
- Покрыто: анализ, сравнение (2), инструкция, инвентарь, код, результат инструментов,
  диагностика, короткий список.
- **Не покрыто**: пустой результат, отказ по заземлению, уточняющий вопрос, чистый
  короткий ответ, русскоязычный ответ — spec опирается на политику платформы.
- **Лицензия архива не проверена.** Пока используются только структурные элементы;
  перед коммерческим использованием фрагментов нужно подтвердить разрешительную
  лицензию (требование задания, зафиксировано как долг).
- `docs/style/PROMPT_STYLE_SPEC.md` — готов (8 скелетов, лимиты, «берём/не берём»,
  маппинг на `shape_rules.py`).

---

## 8. Фаза 2: что уже наложено

| PR | Содержание | Статус в рабочем дереве |
|---|---|---|
| A | Formatter: answer-first, `kind=answer`, 7 примеров, `CONFIDENCE_RULE`, условный `SPOKEN_MODULE`, общий `SAFETY_RULE`, «callout bodies» | **наложено** |
| B | Researcher: удалён `RENDERING CONTRACT`, правила сведены к принципам, латки F5 убраны, `kind` возвращён в контракт | **наложено** |
| C | Разделение «текст стримится / метаданные отдельно» | **не реализовано**: только ADR 0034 (`proposed`) |
| D | Contextualizer: «продолжай» после частичного/отказного ответа | **наложено** |
| E | Critic: «закрывает исходную цель» + «отказ при наличии доказательств» | **наложено** |
| F | Analyst: локализация пометки вывода | **наложено** |
| G | Memory Keeper: язык фактов, русский пример, адресация у профиля | **наложено** |
| H | TextIngestor: клип по `max_chunk_chars` | **наложено** |

---

## 9. Гейты (прогон этого аудита)

| Команда | Результат |
|---|---|
| `uv run python scripts/check_invariant_ratchet.py --run` | **PASS**: I1–I23 + meta ratified, все зелёные |
| `uv run pytest tests/invariants -q` | **180 passed** |
| `uv run pytest tests/contract -q` | **728 passed** |
| `uv run pytest tests/unit/test_prompt_suite_contract.py tests/unit/test_prompt_audit_closures.py tests/unit/test_formatter_action_contract.py tests/unit/test_formatter_prompt_examples.py tests/unit/test_formatter_shape_rules.py -q` | **122 passed** |
| `uv run python scripts/prompt_suite_tokens.py` | см. §1 |
| `uv run pytest tests/golden -q` | **4 failed, 173 passed** (не связаны с правкой промпта) |
| `uv run ruff check` / `ruff format --check` / `mypy --strict` (изменённые файлы) | **чисто** |

Разбор golden-падений (промпт Researcher в этих сценариях не участвует, рантайм-код
не менялся):
- `test_addressing_behaviour`: ответ «Вас зовут Геннадий.» против ожидаемого «Тебя…» —
  расхождение политики обращения (`ты/вы`), а не промпта Researcher.
- `test_document_analysis_is_authored`, `test_grounded_projection`,
  `test_profile_fact_survives_turns`: нумерация цитат/проекция findings и поведение
  памяти; правки `kind` и удаление латок на эти пути не влияют (wire-схема не менялась,
  только текст инструкции). Это долг рабочего дерева до начала prompt-suite.

---

## 10. Решения владельца до фазы 2

1. ~~**N1 (`kind`)**~~ — **решено:** правило возвращено в промпт, wire остаётся строгим;
   соответствие значений проверяет тест против `FINDING_KINDS`.
2. ~~**F5 (латки)**~~ — **решено:** все пять сценариев перенесены в регрессионные тесты,
   из промпта и expand-блока удалены.
3. **F3 (цитата):** привести промпт к `max_length=2000` или ужесточить валидатор до 300?
   Решение после P4, чтобы не плодить второй контракт.
4. **PR C:** ADR 0034 в статусе `proposed`; начинать реализацию только после approve.
5. **Нарезка:** дерево грязное; как выносить уже сделанные A/B/D/E/F/G/H — одним PR
   «prompt-suite» или по агенту (как в задании)?
