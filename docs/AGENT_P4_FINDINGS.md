# AGENT_P4_FINDINGS — почему N3 отказывал и что изменено

**Дата:** 2026-12-04  
**Ветка:** `dev` (без коммитов)  
**Синтетика:** договор `tests/fixtures/agent_n/repro/Договор_оказания_услуг.docx`,
stub `tests/fixtures/agent_n/contract_87_fragments.txt`. Реальных данных нет.

## 1. Короткий вывод

N3 отклонялся не потому, что «реквизитов нет», и не потому, что файл не прочитан.
Он отклонялся на **монтировании findings**: `evidence_measure` признавал только
дословное совпадение целого предложения ответа с источником. Реквизиты в docx лежат
таблицей; модель отвечала пересказом/склейкой ячеек, `classify_quote(...) != "verbatim"`,
`findings == ()`, и I2-гейт уходил в `honest_refusal`.

P4 добавляет второй, независимый путь: **значение поля ⊆ фрагмент-источник**
(после нормализации) → `Finding`; плюс агентное дочитывание непрочитанных чанков.
Дословность целого предложения осталась для явных «процитируй/дословно».

## 2. Причины-кандидаты: подтверждено / опровергнуто

### Причина 1 — контракт цитаты 300 (промпт) против 2000 (схема)

**Подтверждено как расхождение, но не как единственная причина N3.**

- До P4 промпт требовал «one sentence or less, at most 300 characters»:
  `src/palatium_ai/application/agents/researcher/prompts.py` (HEAD-версия, строка
  с `at most 300`).
- Схема принимала до 2000: `src/palatium_ai/domain/agents/evidence.py:44-46`
  (`QUOTE_MAX_CHARS = 2000`), поле `quote` — `evidence.py:81`.
- Строка таблицы реквизитов в синтетическом договоре короче 300 символов, поэтому
  само по себе число 300 её не отбрасывало. Отбрасывал **verbatim-предикат**:
  цитата модели не была непрерывной подстрокой (причина 2).

**Исправление:** один предел в коде — `QUOTE_MAX_CHARS = 2000`; промпт больше не
называет своё число, а ссылается на предел:
`researcher/prompts.py:119` («one span, at most 2000 …»). Пин промпта обновлён в
`src/palatium_ai/application/agents/evals/prompt_revisions.py`.

**Тест:** `tests/unit/test_value_grounding.py::test_quote_limit_is_one_number_for_prompt_schema_and_mint`.

### Причина 2 — заземление требовало дословной целой фразы, а не значения

**Подтверждено. Это корневая причина.**

- `src/palatium_ai/application/services/evidence_measure.py:94-121`
  (`findings_from_answer`): предложение ответа обязано пройти
  `classify_quote(body, source_text) == "verbatim"`.
- `evidence_measure.py:197-218` (`findings_from_claims`): то же для claims.
- Следствие: пересказ «Заказчик — ООО «Ромашка», УНП …» при наличии этих значений
  в ячейках таблицы не даёт ни одного finding.
- Гейт: `src/palatium_ai/application/orchestration/selectors.py:680-703`
  (`decide_after_worker`): `grounding == "required"` и пустые `result.findings`
  → `honest_refusal`. Это и есть I2.

**Исправление:** `src/palatium_ai/domain/policies/value_grounding.py`
(новый файл):

- `classify_ask` (стр. 174-183): `quote_required` только для «процитируй/дословно/
  verbatim/word for word»; фактические вопросы — `factual_fields`.
- `normalize_value` (стр. 240-246): пробелы, регистр, ё, группировка чисел,
  разделители дат/пунктуация, табы ячеек.
- `value_in_fragment` (стр. 248-253): значение после нормализации входит в
  нормализованный фрагмент.
- `extract_field_hits` (стр. 278-303) + `mint_findings` (стр. 330-359): поле,
  значение, фрагмент; `evidence.quote` — реальный непрерывный фрагмент источника
  (I3 не ослаблен), выдуманное значение отбрасывается.
- `pending_fields` (стр. 379-388) возвращает только неподтверждённые поля; одно
  неподтверждённое поле не обнуляет остальные.
- `DEFAULT_REQUISITE_FIELDS` (стр. 147-154) — справочник полей реквизитов:
  стороны, номер/дата, предмет, цена/срок, банк, **подписи**. Подписи берутся из
  строки с ролью, слотом `___` и именем (`_extract_signatures`, стр. 568-582);
  голая шапка «Подписи сторон» фактом не считается.

**Тесты:** `tests/unit/test_value_grounding.py` — таблица, подписи (слот `___` +
имя; шапка без имени не факт), выдуманное значение, дедупликация, цитатный запрос,
лимит цитаты.

### Причина 3 — не было шага «дочитать недостающее»

**Подтверждено частично: шага поиска по уже прочитанному телу не было; бюджет hops
при этом уже был 4, а не 2.**

- Бюджет: `src/palatium_ai/domain/policies/researcher_observation.py:21`
  (`MAX_TOOL_HOPS = 4`) — и в HEAD, и сейчас. Утверждение «≤2 hops» для этого
  гейта не подтвердилось.
- Ограничения чтения существовали, но другого рода: `CHUNKED_SYNTHESIS_MAX_CHUNKS = 8`
  (`researcher/config.py:88`), лимит символов read-бюджета (`mcp_path.py:1223-1227`),
  map по 3 чанкам за проход (`mcp_path.py:1686`).
- Не было шага: «после первого синтеза остались неподтверждённые поля → найди
  подходящие **непрочитанные** чанки и сделай ещё один map».

**Исправление (внутри Worker, граф не менялся):**

- `src/palatium_ai/application/agents/researcher/mcp_path.py:1284-1300` — вызов
  `_unread_field_search_pass` после измерения первого синтеза.
- `mcp_path.py:1779-1876` — сам проход: `pending_fields` → `select_unread_chunks`
  (покрытые чанки исключены) → детерминированный mint по всему телу → при
  необходимости один ограниченный map по 3 непрочитанным чанкам.
- `src/palatium_ai/domain/policies/researcher_observation.py:143-158` —
  `should_unread_field_search`: только фактический вопрос, только при pending-полях,
  только при наличии непрочитанных чанков, только пока `completed_hops < ceiling`.
- Ожидаемые поля — данные: `DEFAULT_REQUISITE_FIELDS` (стр. 147-154) и
  `SECTION_KEYWORDS` (`value_grounding.py:128-135`), без веток кода под сценарий.
- `covered_chunk_ids` приходят из map-прохода; повторно эти чанки не читаются.

**Тесты:** `tests/unit/test_unread_field_search.py` (гейт, бюджет, порядок чанков,
исчерпание источника).

### Причина 4 — DocxParser 7 окон × 1200, TextIngestor клипует 800, stub завышал

**Подтверждено как латентный дефект ингестии и как дефект harness; не как прямая
причина отказа N3.**

- Реальный docx: `tests/fixtures/agent_n/repro/n3_pipeline_compare.json` —
  `extracted_chars: 6814`, `chunk_text_count: 7` при `max_chars=1200`,
  `paragraph_units: 143`, таблица и IBAN/BIC в извлечении есть.
- Stub: `chars: 6698`, `chunk_text_count: 87`, `paragraph_units: 139`. Старый
  baseline «N3 5/5» был снят на stub из 87 абзацев, поэтому завышал доступность
  реквизитов (кандидат подтверждён).
- TextIngestor до P4: `_CHUNK_CHAR_LIMIT = 800` (HEAD-версия
  `text_ingestor/prompts.py`), при чанкере `DEFAULT_MAX_CHUNK_CHARS = 1500`
  (`text_ingestor/config.py:19`). Хвост длинного чанка не попадал в контекстный
  префикс. Это влияет на **индексный префикс**, а не на тело `read_attachment`,
  поэтому отказ N3 этим одним не объясняется.
- Сейчас клип равен лимиту чанкера: `text_ingestor/prompts.py:11-16`
  (`_CHUNK_CHAR_LIMIT = DEFAULT_MAX_CHUNK_CHARS`), `build_context_prefix_user_prompt`
  (стр. 74-93) режет по тому же `max_chunk_chars`.

**Тест:** `tests/unit/test_value_grounding.py::test_table_only_docx_keeps_the_cell_tail_for_search_and_citation`.
Harness для N3/N5/N8–N10 теперь парсит docx настоящим `DocxParser` и кладёт
извлечённый текст в fence (`evals/agent_n/live_runner.py`, `live_attachments.py`,
`live_mcp.py`).

### Причина 5 — текст отказа не сообщает причину и следующий шаг

**Подтверждено для прод-сбоя; на текущем коде уже исправлено, P4 добавляет
полевой отказ.**

- FTL-ключ: `src/palatium_ai/locales/ru.ftl:25` — сейчас называет, что искали
  («по запрошенным полям»), что не утверждает отсутствие, и следующий шаг
  («уточните поле или приложите другой файл»). Та же формулировка в `en.ftl:25`.
- P4 не показывает пользователю метрику «N из M»: отказ/частичный ответ называет
  **поля** (`FIELD_LABELS_RU`), а не проценты покрытия.
- Для N5/N9 наблюдаемый ответ: «Просмотрел документ: «условие о
  киберстраховании» в документе не найдено» — без дампа договора и без выдумки.

## 3. Что именно отклоняло ответ (входы и пороги)

| Параметр | Значение |
|---|---|
| Вход | «какие реквизиты договора» + attachment fence из docx |
| ground | `grounding="required"`, `grounding_reason="needs user file contents"` |
| Тело | 6814 символов, 7 окон по 1200, 143 paragraph-units |
| Реквизиты в теле | есть: стороны, №/дата, предмет, цена/срок, таблица банка (IBAN/BIC), подписи |
| Условие отказа | `selectors.decide_after_worker`: `required` и `not result.findings` |
| Причина пустых findings | `evidence_measure.findings_from_*`: `classify_quote != "verbatim"` |
| FTL | `grounding_required_no_evidence` (`locales/ru.ftl:25`) |
| Порог цитаты | `QUOTE_MAX_CHARS = 2000` (один для промпта, схемы, mint) |
| Map | до 8 чанков, по 3 за проход; unread-проход — до 3 чанков |
| Hops | `MAX_TOOL_HOPS = 4`; unread-проход прекращается на ceiling |

## 4. Осталось / нужно решение владельца

1. **Предел цитаты** — зафиксирован 2000 в коде; если владелец хочет иное число,
   менять только `QUOTE_MAX_CHARS` и пин промпта (тест это стережёт).
2. **Справочник полей по типам документов** — сейчас `DEFAULT_REQUISITE_FIELDS`
   и `SECTION_KEYWORDS` заданы данными в `value_grounding.py`, но без конфиг-файла
   по типу документа (договор/акт/счёт). Расширение — отдельной задачей, без
   веток кода под сценарий.
3. **Покрытие «N из M»** — метрика считается по параграфам, а не по чанкам;
   в текст не выводится, пока не станет честной.
