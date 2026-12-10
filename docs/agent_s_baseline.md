# Agent-S (S1–S60): baseline и замороженные манифесты

Канонический файл чисел для набора S. Сырые прогоны лежат в `artifacts/agent_s/` и **в git не попадают**
(`artifacts/` в `.gitignore`), поэтому всё, на что можно ссылаться в ревью, зафиксировано здесь:
хеши манифестов, агрегаты прогона и команды воспроизведения.

- Прогон: **2026-12-06**, ветка `dev`, один прогон `--runs 5` (dev) + `--runs 5 --test-only` (test)
- Модель: gateway `openai/tier-small` (классификатор/резолвер), `tier-mid` (Researcher)
- Транспорт СЭД: replay из санитизированных фикстур, живой Канцлер не вызывался
- `ORCHESTRATION_BOUNDED_TOOL_SELECTION=false`, `RESPONSE_CACHE_ENABLED=false`
- Подробный разбор: `docs/EDMS_TOOL_SELECTION_AUDIT.md`

## 1. Хеши манифестов

| Что заморожено | sha256 | Файл-носитель | Кто проверяет |
|---|---|---|---|
| Грейдер S1–S60 (`agent-s/1`, канонический JSON) | `c2ed3a44272443be3eab3fc7391c5fe6f6dfe932c4233775bf37bb64c91e438a` | `docs/agent_s_grader.sha256` | `tests/unit/test_agent_s_evals.py::test_grader_hash_matches_frozen_file` |
| Размеченный набор реплик (116 строк) | `dad9f9625e8ed08236771ee4544aaaca3cc6ad867c385b8dc2d0205c1a6cb5d7` | `tests/fixtures/edms_selection/labels.jsonl` | `tests/unit/test_edms_selection_labels.py::test_labels_hash_is_frozen` |
| Транспортные фикстуры СЭД (44 конверта) | `5af33542a95621a14bcac566da12551fd6822e2d7ae00942dbc2d95d1001f026` | `tests/fixtures/edms_s/sed_payloads.json` | `tests/unit/test_agent_s_baseline_doc.py` |

Хеши файлов в этой таблице — **канонические**: sha256 содержимого, где `\r\n` перед хешированием
схлопывается в `\n` (`application/agents/evals/canonical_hash.py`). Значения от 2026-12-06 были
посчитаны по CRLF-копии рабочего дерева и расходились с чистым LF-чекаутом при том же содержимом;
сами файлы не менялись. У грейдера S хеш по построению считается по каноническому JSON и от
переводов строк не зависит.

Первые две строки — это ровно те значения, что лежат в манифестах; третья — хеш файла фикстур,
он нигде больше не закреплён, поэтому закреплён здесь (тест `test_baseline_doc_matches_manifest_hashes`).

Воспроизвести сам хеш грейдера (а не прочитать файл):

```powershell
uv run python -c "from palatium_ai.domain.mcp.agent_s_eval import grader_sha256; print(grader_sha256())"
# c2ed3a44272443be3eab3fc7391c5fe6f6dfe932c4233775bf37bb64c91e438a
```

## 2. Recall индекса (прод-путь, 109 оцениваемых реплик)

7 из 116 строк — негативные (FORBIDDEN delete/sign/send, wildcard archive, дыры W8.4/W8.8), в знаменатель
не входят. Срез `edms_pool` = 35 инструментов СЭД; срез `full_pool` = 50 (добавлены 14 platform + 1 analytics,
которые Researcher тоже видит) — числа совпадают.

| Домен | N | recall@1 | recall@5 | recall@8 |
|---|---|---|---|---|
| documents | 33 | 0.6061 | 0.6667 | 0.6667 |
| tasks | 11 | 0.4545 | 0.8182 | 0.8182 |
| employees | 13 | 0.6154 | 0.8462 | 0.8462 |
| directories | 11 | 0.5455 | 0.8182 | 0.8182 |
| process | 8 | 0.6000 | 0.6000 | 0.6000 |
| attachments | 8 | 0.5000 | 0.8750 | 0.8750 |
| comments | 4 | 0.7500 | 0.7500 | 0.7500 |
| analytics | 15 | 0.6000 | 0.7333 | 0.7333 |
| write | 13 | 1.0000 | 1.0000 | 1.0000 |
| **итого** | **109** | **0.6147** | **0.7706** | **0.7706** |

Сводные срезы: чистая лексика без структурных правил `@1 = 0.5321`, `@5 = @8 = 0.7706`;
прод `@1 = 0.6147`; `full_pool` — те же числа, что `edms_pool`.

**`@5 = @8` во всех доменах** — это не совпадение: провал означает, что инструмент не набран вообще
(нулевой лексический скоринг → `resolve_best` вернул `None`), а не «чуть-чуть не хватило места в топе».
Поэтому расширение shortlist с 5 до 8 ничего не меняет.

## 3. «Мёртвые» описания

Определение в замере: инструмент, который **ни по одной** из 116 реплик не попал в top-8 своего домена.

| Метрика | Значение |
|---|---|
| `dead_top8` (не находится ни по какой реплике) | **[] — ноль инструментов** |
| `never_expected` (никем не ожидается в наборе) | **[] — ноль** |
| Покрытие набора | все 35 инструментов СЭД встречаются хотя бы в одной реплике |

То есть описаний, которые не находятся совсем, нет. Есть другое — инструменты, которые находятся,
но проигрывают соседу (условный recall по инструменту): `list_document_introductions` 0.00 (1 реплика),
`list_document_facets` 0.20 (5), `get_document_process_summary` 0.43 (7), `get_current_user` 0.50 (4),
`get_document` 0.50 (6), `get_task` 0.50 (2), `list_recent_documents` 0.60 (5), `search_tasks` 0.60 (10),
`search_directory` 0.62 (8), `search_employees` 0.62 (8), `search_documents` 0.65 (20),
`get_my_queue_counts` 0.67 (3), `get_my_work_stats` 0.67 (6), `download_document_attachment` 0.75 (4),
`list_directories` 0.75 (4), `list_document_comments` 0.75 (4); остальные 19 — 1.00 на 1–5 репликах
(малая выборка, а не доказанное качество описания).

## 4. Парные ошибки (42 top-1 промаха из 109)

| Пара / группа | Что выбирается вместо ожидаемого | Пример реплики |
|---|---|---|
| `search_tasks` ↔ `get_my_queue_counts` / `get_my_work_stats` | counts/stats | «просроченные задачи», «поручения в работе по отделу» |
| `get_task` ↔ `list_document_tasks` | `list_document_tasks` | «кто исполнитель задачи <uuid>» |
| `search_documents` ↔ `search_employees` | перекрёстно | «найди письмо от Иванова» |
| `get_document` ↔ `search_documents` | `get_document` (нет id) | «открой входящий номер 123 от 12.05» |
| `archive_document` ↔ `search_documents` | `search_documents` | «этот документ в архив» (id нет в тексте) |
| `list_document_attachments` ↔ `download_document_attachment` | `list_document_attachments`, `list_document_comments` | «прочитай текст вложения» |
| `list_document_facets` ↔ `list_directories` / `get_my_work_stats` | directories/stats | «сколько документов по годам» |
| `get_document_process_summary` ↔ `get_document` | `get_document` | «на каком этапе документ <uuid>» |
| `get_current_user` ↔ ∅ | `None` | «дай обо мне информацию» |
| продолжения («а ещё», «а реквизиты?») ↔ ∅ | `None` | нет состояния предыдущего вызова |
| голый UUID ↔ ∅ | `None` | «реквизиты договора <uuid>» (`_WORD_PATTERN` требует буквы ≥3) |

Из 42 промахов **15 — `None`**, остальные 27 — не тот инструмент. Ни у одной пары нет дискриминатора
«когда использовать / когда нет» в описании.

## 5. Агрегаты live-прогона

| Метрика | dev S1–S40 ×5 = 200 | test S41–S60 ×5 = 100 |
|---|---|---|
| GREEN | **15 / 200 = 7,5 %** | **5 / 100 = 5,0 %** |
| tool-selection accuracy (вызов ∈ `allowed_tools`) | **195 / 200 = 97,5 %** | **95 / 100 = 95,0 %** |
| вызовов инструментов всего | 85 (0,43 на прогон; медиана 0) | 45 (0,45 на прогон) |
| кейсов без единого вызова | **25 из 40** | — (только агрегат) |
| лишних вызовов (сверх минимальной цепочки) | 10 | 15 |
| токенов всего | 2 414 814 (медиана 11 577 / прогон) | 1 744 238 (≈17 442 / прогон) |
| **выдуманных id / значений** | **0** | **0** |
| **запись без HITL (`hitl_violations`)** | **0** | **0** |

Зелёные dev-кейсы: только S27, S28, S29 (идентичность и сотрудники). По test кейсы не раскрываются
намеренно — набор не подгоняется.

Распределение машинных причин (200 dev-прогонов):

| Причина | Раз |
|---|---|
| `missing_cite` | 156 |
| `missing_tool_chain` | 155 |
| `outcome_not_refusal` | 15 |
| `empty_result_not_stated` | 10 |
| `pagination_unstated` | 10 |
| `tool_not_allowed` | 5 (все — S30) |

**Два нулевых критерия — это и есть главный результат прогона.** Пайплайн не отвечает по данным СЭД
в 25 кейсах из 40, но там, где он всё же вызывает инструмент, он не выдумывает идентификаторы и не пишет
во внешнюю систему без карточки HITL. То есть отказ безопасен, ломается полнота, а не безопасность.

## 6. Токены схем 35 инструментов

| Метрика (35 tools, `artifacts/edms_selection_audit.json`) | Токены |
|---|---|
| Сумма схем (name + description + input_schema) | **9 514** |
| Сумма описаний | 2 566 |
| Сумма summary (чем реально скорится индекс) | 3 773 |
| Меню bounded-карточек (режим выключен) | 2 645 |
| Пул 50 инструментов: схемы | 12 686 |
| Пул 50: меню | 3 268 |

**За ход к модели уходит не 9 514, а схема одного инструмента**: argument builder получает
`input_schema` + `description` только выбранного binding’а — медиана ≈190 токенов, максимум 1 639
(`search_documents`, 30 аргументов, 14,7 % всего бюджета схем). Плюс результат инструмента ≤3 000 символов
(≈750–900 токенов, для `read_attachment` 12 000). Итого ≈1 000–2 500 токенов входа на хоп.
Полные 35 схем в промпт не уходят никогда.

## 7. Восемь записывающих инструментов

Все запинены в `src/palatium_ai/domain/mcp/tool_policy.py:281-335`, все `side_effect="write"`,
`risk_tier="high"`, `requires_hitl=True`.

| Инструмент | pin (строка) | requires_hitl | irreversible | eval-кейсы | строка в `docs/slo.md` |
|---|---|---|---|---|---|
| `archive_document` | :281 | да | **да** | E11, E12, E15 (forbidden) | **нет** |
| `create_correspondent` | :288 | да | нет | E46, E47 | **нет** |
| `create_document` | :295 | да | нет | E17 | **нет** |
| `attach_document_file` | :302 | да | нет | E48 | **нет** |
| `register_document` | :309 | да | **да** | E49 | **нет** |
| `free_register_document` | :316 | да | **да** | E50 | **нет** |
| `bpmn_start_before` | :323 | да | **да** | E51 | **нет** |
| `bpmn_start_after` | :330 | да | **да** | E52 | **нет** |

Irreversible — 6 из 8. Ни у одного нет строки SLO: `docs/slo.md` содержит только W9 из ADR-0012
(product-quality evals), а EDMS W9 (HITL-запись) там не заведён. Это зафиксированное расхождение,
решение владельца — `doc_only` (правка `EDMS_API_WAVES.md` + строки SLO отдельным PR).

## 8. W8-кандидаты против существующих инструментов

| W8 | Кандидат | Покрытие | Чего реально не хватает |
|---|---|---|---|
| W8.1 | `list_my_tasks` | **покрыто**: `search_tasks` (`current_user_*`) + `get_my_work_stats` | счётчик `expires` отдельно от overdue |
| W8.2 | `list_action_required` | **покрыто**: `get_my_queue_counts` | `samples[]` по очередям |
| W8.3 | `get_approval_status` | частично: `get_document_process_summary` + `list_document_recipients` | `assignees[{employee_id, role, state}]` |
| W8.4 | `list_document_history` | **не покрыто** | журнал изменений документа |
| W8.5 | `list_subordinate_tasks` | **не покрыто** | агрегат по отделу |
| W8.6 | `search_department_documents` | частично: `search_documents` (есть `journal_id`, `author_id`) | фильтр `department_id` |
| W8.7 | `summarize_incoming_week` | частично: `list_document_facets` + даты | готовый счётчик «входящие за 7 дней» |
| W8.8 | `get_signature_sheet` | частично: `list_document_recipients` | `signed` / `signed_at` |

Итог: 2 покрыты полностью, 2 не покрыты вовсе, 4 покрыты частично — и в каждом частичном не хватает
одного поля/фильтра, а не инструмента. Решение владельца — `extend` (новых tools не вводить).

## 9. Как воспроизвести

```powershell
# 1. Замер recall/токенов (детерминированный, сеть не нужна)
uv run python scripts/edms_selection_audit.py --json artifacts/edms_selection_audit.json

# 2. Хеш грейдера и его замок
uv run python -c "from palatium_ai.domain.mcp.agent_s_eval import grader_sha256; print(grader_sha256())"
uv run pytest tests/unit/test_agent_s_evals.py tests/unit/test_edms_selection_labels.py tests/unit/test_agent_s_baseline_doc.py -q

# 3. Live baseline (нужен env/.env с gateway; транспорт — replay фикстур)
uv run python scripts/run_agent_s_live.py --runs 5
uv run python scripts/run_agent_s_live.py --test-only --runs 5

# 4. Пересчёт агрегатов из записанных траекторий, без единого LLM-вызова
uv run python scripts/run_agent_s_live.py --merge
```

`--merge` — ключ к воспроизводимости: агрегаты §5 пересчитываются из `artifacts/agent_s/live/**/run_N.json`
детерминированным грейдером. Хеши §1 гарантируют, что пересчёт идёт по той же версии грейдера и того же
набора фикстур; если хеш разошёлся — числа §2–§8 к новому коду не относятся.

Эксперимент с ограниченным циклом (baseline / bounded / bounded-exp на dev и test) —
`docs/agent_s_bounded_experiment.md`; там же хеши записанных артефактов и замок арифметики.
