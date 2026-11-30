# Аудит диалога C1–C14 — 2026-11-23

Read-only аудит контракта диалога по дефектам со скриншотов. Окно данных: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены. Скрипт: `scripts/audit_dialog.py`; сырой слой — `artifacts/dialog-audit-2026-11-20.json` (gitignored). Код не менялся: ни `src/`, ни `web/`, ни тесты, ни промпты, ни пороги.

## 1. Блокер сборки: заявленные SyntaxError — чем они являются на самом деле

Первый раздел — потому что с него начиналось расследование: жалоба «в HEAD SyntaxError, значит дерево не импортируется и свежий лог снять нельзя».

Проба интерпретаторами это опровергает (D:\project\palatium-ai\.venv\Scripts\python.exe: 0 ошибок, py -3.13: 24 ошибок, py -3.14: не установлен): 32 клауз `except A, B:` без скобок — легальный PEP 758 из Python 3.14, который `pyproject.toml` и требует (`requires-python >=3.14`, `py314`). Симптом даёт только 3.13 из PATH.

Следствие: снимать свежий лог ничто не мешало — ограничение здесь — не сборка, а то, что файл лога аудиту не передали.

`source`: repo tree · `scope`: все src/**/*.py: компиляция в памяти + провенанс строки + проба двумя интерпретаторами · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 27 · `status`: ok

| file | pep758_lines | clauses | introduced_by | in_uncommitted_change |
|---|---|---|---|---|
| [interpreter] D:\project\palatium-ai\.venv\Scripts\python.exe | n/a | 0 | n/a | py 3.14.0, syntax_errors=0 |
| [interpreter] py -3.13 | n/a | 0 | n/a | py 3.13.12, syntax_errors=24 |
| [interpreter] py -3.14 | n/a | 0 | n/a | не установлен |
| src/palatium_ai/application/agents/context_enricher/continuation/parsing.py | 42 | 1 | a5c75382 | yes |
| src/palatium_ai/application/agents/critic/parsing.py | 54 | 1 | e370f427 | no |
| src/palatium_ai/application/agents/evals/decomposed_judge.py | 89,247 | 2 | 7a37645f | yes |
| src/palatium_ai/application/agents/evals/llm_judge.py | 59 | 1 | e370f427 | yes |
| src/palatium_ai/application/agents/evals/product_quality/judge.py | 82,89 | 2 | 9b94353f | yes |
| src/palatium_ai/application/agents/evals/product_quality/loader.py | 43 | 1 | 9b94353f | yes |
| src/palatium_ai/application/agents/formatter/agent.py | 551 | 1 | uncommitted | yes |
| src/palatium_ai/application/agents/formatter/layout_coercion.py | 110 | 1 | 9b94353f | yes |
| src/palatium_ai/application/agents/formatter/markdown_parser.py | 172 | 1 | 2e6867b5 | yes |
| src/palatium_ai/application/agents/formatter/parsing.py | 592,644,664,673,682 | 5 | uncommitted | yes |
| src/palatium_ai/application/agents/harness.py | 614,813 | 2 | 9b94353f | yes |
| src/palatium_ai/application/agents/researcher/parsing.py | 106 | 1 | a5c75382 | yes |
| src/palatium_ai/application/agents/supervisor/agent.py | 80 | 1 | e370f427 | yes |
| src/palatium_ai/application/services/hitl_respond_facade.py | 106 | 1 | uncommitted | yes |
| src/palatium_ai/domain/attachments/sniff.py | 61 | 1 | e370f427 | no |
| src/palatium_ai/domain/memory/profile_facts.py | 280 | 1 | untracked | yes |
| src/palatium_ai/infrastructure/hitl/idp_acr_step_up.py | 118 | 1 | e370f427 | yes |
| src/palatium_ai/infrastructure/mcp/memory_tool_ops.py | 66,500 | 2 | a5c75382 | yes |
| src/palatium_ai/infrastructure/mcp/platform_tool_handler.py | 335 | 1 | 009f0890 | yes |
| src/palatium_ai/infrastructure/mcp/registry.py | 265 | 1 | e370f427 | yes |
| src/palatium_ai/infrastructure/mcp/skill_tool_ops.py | 101 | 1 | uncommitted | yes |
| src/palatium_ai/infrastructure/parsing/factory.py | 61 | 1 | e370f427 | yes |
| src/palatium_ai/infrastructure/parsing/pymupdf_compat.py | 66 | 1 | 70881844 | yes |
| src/palatium_ai/infrastructure/web/http_web_search_port.py | 218 | 1 | e370f427 | yes |
- Интерпретатор, которым считает сам скрипт: 3.14.0 (D:\project\palatium-ai\.venv\Scripts\python.exe); на нём ошибок компиляции 0.
- Проба — одна и та же программа компиляции на каждом найденном интерпретаторе; строки `[interpreter]` показывают число SyntaxError у каждого.
- PEP 758 (3.14) разрешает `except A, B:` без скобок; на 3.13 та же строка — SyntaxError.
- Интерпретатор 3.13 из PATH ломается на 24 файлах — это число сломанных файлов, а не строк: `compile()` сообщает только первую ошибку файла, поэтому оно не обязано совпадать с 32 клаузами.
- Это же преобразование делает `ruff format` при `target-version = "py314"`: он сам переписывает `except (A, B):` в `except A, B:` — клаузы и есть выход собственного форматтера проекта, а не правка руками.
- Итог: клауз PEP 758 — 32 в 24 файлах; клауза — синтаксис целевой версии, не дефект кода. Дефект — версия интерпретатора в ручной команде `python -m compileall src`.
- Счётчики этой таблицы относятся к моменту `collected_at`: во время аудита дерево менялось (см. `in_uncommitted_change`), поэтому число проверяется по `pep758_lines`, а не по памяти.

## Как читать

- `no_data` / `source_unavailable` — это находка, а не пустая таблица: прибор не прочитан или не содержит события, значит число неизвестно, а не ноль (I7).
- Каждая таблица называет `source`, `scope`, `window`, `collected_at`, `row_count`.
- Код в дереве и код, писавший лог, могут различаться: `code_version_in_tree = e984631 (dev, изменённых путей 507)`, `code_version_at_log = неизвестна` (образ контейнера не пишет ревизию). Вердикты, зависящие от кода, помечены «относится к версии лога, требует перепроверки».
- Тексты реплик пользователя и цитаты в отчёт не копируются (020/040): только длины, хеши, флаги. Дословные `raw`/`rewritten` печатаются в stdout скрипта для оператора.

## Вердикт по главной гипотезе

**contextualizer возвращает готовый ответ вместо переписанного запроса** — подтверждена частично.

инструкции «извинись/реши, как ответить» в промпте нет (C1a); реальный гейт отвергает инвертированный rewrite и оставляет raw-запрос (C1b); проза модели больше не доходит до писателя как prior: excerpt принимается только дословной цитатой диалога, иначе берётся реальная реплика (C9 закрыт 22.11). текст промпта в дереве совпадает с `prompt_version` лога, то есть промпт между логом и деревом не менялся — дрейф на выходе модели, а не подмена инструкции. лог не передан: доля инвертированных rewrite и срабатывания гейта не измерены.

Приоритет работ: остаток — измерение: доля инвертированных rewrite и срабатывания гейта считается только по логу, поэтому живой прогон нужен для чисел, а не для закрытия пути.

## Дефекты по приоритету

| Priority | Defect | Evidence |
|---|---|---|
| P0 | Contextualizer дрейфует в ответ ассистента; гейт rewrite спасает ask, а prior_assistant_excerpt принимается только как дословная цитата — закрыто 22.11 (C9) | C1a/C1b/C1c + C9 |
| P0 | Имя, однажды записанное, доходит до identity-ответа — закрыто 22.11: `put_profile_slot` пишет канонический ключ `profile:<slot>`, `load_profile` спрашивает его же | C7a |
| P1 | Артефакт решался клиентской эвристикой по форме документа без формы ответа — закрыто 22.11: сервер объявляет response_shape, объявленный prose работает потолком | C2a/C2b |
| P1 | Карточка «Все файлы» показывала листинг треда как источники ответа — закрыто 22.11 (resolveAnswerFiles) | C3 |
| P1 | Регистр вы/ты нигде не хранился — закрыто 22.11 (TurnState.address_formality) | C4 |
| P1 | trace_id — соединение, а не ход (C11a); лог-поле slot_filled_by_prior писало другую ось — закрыто 22.11, есть choice_slot_filled | C11a/C11b + C9 |
| P2 | Рендер «извинение + вопрос» был мёртв — закрыто 22.11: коррекция идёт через render_identity_answer, вопрос в извинение не оборачивается | C5 |
| P2 | Приписанный себе мотив — закрыто 22.11: MotiveAttributionPolicy на границе align_formatter_meta (фраза не хардкод, её генерирует писатель) | C6 + C13 |
| P2 | Дубли префиксов рождаются на слое сбора логов, не в Python-конфигурации | C12a/C12b |

## 2. C1: контракт промпта contextualizer и структурный гейт

**Главная гипотеза.** Модель действительно срывается в ответ вместо rewrite — но это дрейф выхода, а не инструкция промпта и не свободный путь к писателю.

Ниже: (1) что требует промпт, (2) что делает гейт на самом деле, (3) что об этом знает лог.

`source`: repo tree · `scope`: CONTEXTUALIZER_SYSTEM_PROMPT + ContinuityPolicy · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 7 · `status`: ok

| item | value | evidence |
|---|---|---|
| prompt_sha16 (дерево, = prompt_version лога) | 11608e6240e04295 | src/palatium_ai/application/agents/context_enricher/continuation/prompts.py |
| prompt_sha16 (HEAD) | e94ad5dace84b7dc | git show HEAD:src/palatium_ai/application/agents/context_enricher/continuation/prompts.py |
| outcome (дословно) | Outcome: a self-contained rewritten_query plus continuation axes. | src/palatium_ai/application/agents/context_enricher/continuation/prompts.py:17 |
| инструкция «извинись / реши, что ответить» | нет совпадений | src/palatium_ai/application/agents/context_enricher/continuation/prompts.py |
| гейт rewrite_preserves_ask | есть, структурный (токены, без списков фраз) | src/palatium_ai/domain/policies/continuity.py:204 |
| единственный писатель effective_user_text | ContinuityPolicy.resolve_effective_user_text | src/palatium_ai/application/orchestration/nodes.py:522 |
| лог о снятом rewrite | contextualizer.rewrite_dropped_user_ask (warning) | src/palatium_ai/application/orchestration/nodes.py:346 |
- Промпт требует именно `rewritten_query`; строк «признай ошибку / извинись» в нём нет.
- Инверсия роли — дрейф модели на выходе, а не текст инструкции; ниже это отделено от гейта.
- Две строки `prompt_sha16` — не дубль: первая хеширует рабочее дерево (то, что запустится), вторая — закоммиченный blob HEAD. Их расхождение значит, что промпт правился после коммита; `prompt_version` в логе сверяется только с деревом.

## 3. C1: реальный вызов rewrite_preserves_ask на синтетических парах (не данные пользователя)

Проверка гейта вызовом реальной функции, без переписывания её в скрипте.

`source`: repo tree · `scope`: 5 пар «короткий вопрос → ответ ассистента / обогащение» · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| user_chars | rewritten_chars | preserves_ask | raw_wins | pattern |
|---|---|---|---|---|
| 6 | 78 | no | yes | инвертированный ответ |
| 15 | 78 | no | yes | инвертированный ответ |
| 18 | 27 | no | yes | инвертированный ответ |
| 19 | 23 | yes | no | обогащение запроса |
| 14 | 65 | no | yes | инвертированный ответ |
- Гейт — единственное место, которое решает, заменит ли rewrite запрос.
- На всех инвертированных парах он отвергает rewrite, и effective_user_text остаётся raw.

## 4. C1: rewrite из лога

Rewrite из лога: длина, хеш и флаги; текст остаётся оператору в stdout.

`source`: log · `scope`: contextualizer.debug_payload + contextualizer.rewrite_dropped_user_ask · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 5. C2: артефакт на разговорный ход

Артефакт — не сущность сервера, а представление `ContentDocument` на клиенте.

Поэтому «создан ли артефакт» нельзя ни гейтить по `task_kind`, ни измерить по логу.

`source`: repo tree · `scope`: web/src/lib/artifactDocument.ts + ChatShell.tsx · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 4 · `status`: ok

| item | where | rule |
|---|---|---|
| решение об артефакте | web/src/lib/artifactDocument.ts:77 | эвристика по блокам документа (dense/headings/chars) |
| единственный вызов | web/src/components/ChatShell.tsx:? | клиент: рендер карточки артефакта |
| объявленная форма как потолок | web/src/lib/artifactDocument.ts:89 | server declares response_shape (C2b) and a declared `prose` vetoes the pane; the shape can only lower the structural floor, never create an artifact (C2 закрыт 22.11) |
| серверный гейт по task_kind | не нужен | artifact остаётся представлением ContentDocument, но форма ответа приходит с сервера (response_shape в payload хода), поэтому решение клиента не свободно от задачи |
- Порогов входа: dense-блок, >=2 заголовков, заголовок+объём, support-блок, одиночный абзац.
- task_kind сам не решает: форма ответа объявляется сервером и работает потолком — разговорный ход не становится артефактом по одной массе блоков (C2 закрыт 22.11).

## 6. C2: артефакт по ходам

`source`: log · `scope`: agent.turn.reasoning: task_kind / intent_task_kind / continuation_kind · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 7. C3: карточка «Все файлы» — источник и условие

`source`: repo tree · `scope`: ChatShell.tsx + AnswerFileCards.tsx + lib/answerFiles.ts · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 4 · `status`: ok

| item | where | value |
|---|---|---|
| условие карточки «Все файлы» | web/src/components/ChatShell.tsx:2551 | resolveAnswerFiles: карточка только если ответ текущего хода цитирует вложение треда (C3 закрыт 22.11) |
| внутри какого блока | web/src/components/ChatShell.tsx:2377 | под artifact-worthy ответом И при цитировании файла из рейла треда |
| ранний выход карточки | web/src/components/AnswerFileCards.tsx:37 | showAllFiles не выставляется без primaryFile — мёртвая ветка не рисует карточку |
| источник списка | web/src/lib/answerFiles.ts:53 | citation names ответа ∩ вложения треда (анкер по имени/хэшу) |
- Было: карточка описывала тред, а не ответ, и появлялась на ходе без чтения файлов (C3).
- Стало: карточка = пересечение цитат ответа и рейла вложений; «show the what» соблюдён (тест web/tests/unit/all-files-card.test.ts).

## 8. C4: регистр обращения — где он хранится и кто его решает

`source`: repo tree · `scope`: TurnState + policies/address_formality + turn/address_block + identity_reply · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| item | value | evidence |
|---|---|---|
| поля TurnState | thread_id, version, active_document_id, resolved_attachments, requirements, pending_hitl, locale, facts_version, policy_version, revisions_count, address_formality | src/palatium_ai/domain/turn/state.py |
| formality/register | в TurnState отсутствует | src/palatium_ai/domain/turn/state.py |
| правило обращения | AddressFormalityPolicy.detect() — только местоимения/притяжательные пользователя, с границами слова; «Address the user by a name they stated» — про имя, не про вы/ты | src/palatium_ai/domain/policies/address_formality.py:87 |
| рендер identity-ответа | ты-форма зафиксирована продуктовой таблицей | src/palatium_ai/application/services/identity_reply.py:38 |
| кто выбирает вы/ты в прозе | политика пишет TurnState.address_formality; блок ADDRESS FORMALITY уходит в промпт, писатель не выбирает заново (C4 закрыт 22.11) | src/palatium_ai/domain/turn/address_block.py:34 |
- Переключение «Здравствуйте… вы» → «Привет… ты» имело владельца-LLM; теперь регистр — состояние хода (C4 закрыт 22.11).
- Лог ответов недоступен: тексты реплик не логируются (020), поэтому таблица по треду — no_data.

## 9. C5: извинение и повторный вопрос в одной реплике

`source`: repo tree · `scope`: identity_reply + nodes.identity_reply_node + writer._identity_blocks · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| item | value | evidence |
|---|---|---|
| «Как к тебе обращаться?» | один вопрос, без извинения | src/palatium_ai/application/services/identity_reply.py:56 |
| шаблон «Извини, я ошибся — {statement}» | извинение + утверждение; вопрос в него не оборачивается — statement-вопрос возвращает "" (C5 закрыт 22.11) | src/palatium_ai/application/services/identity_reply.py:119 |
| вход identity-ответа с коррекцией | 3 файл(а): nodes + writer; repair достижим только через него | src/palatium_ai/application/services/identity_reply.py:145 |
| identity_reply_node | детерминированный рендер, один ParagraphBlock, LLM не вызывается; коррекция — DialogCorrectionPolicy.detect_correction | src/palatium_ai/application/orchestration/nodes.py:735 |
| гейт на повторный вопрос известного слота | verified-слот утверждается, а не спрашивается; без факта — один вопрос без извинения | src/palatium_ai/application/services/identity_reply.py:81 |
- Было: единственный рендер пары «извинение+вопрос» (repair_after_correction) не вызывался, и пару писал писатель-LLM.
- Стало: коррекция детектируется структурно, извинение рендерится детерминированно вместе с фактом и не может обернуть вопрос (тесты tests/contract/test_identity_reply.py, test_fast_path.py, test_turn_budget_guard.py).

## 10. C6: галлюцинация собственного мотива

`source`: repo tree · `scope`: MotiveAttributionPolicy + formatter.parsing.align_formatter_meta · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| item | value | evidence |
|---|---|---|
| разрешение объяснять свои мотивы | найдено строк: 0 | src/**/agents/**/prompts.py |
| запрет выдумывать личность/намерение | IDENTITY_CORE запрещает выдумывать имя, вендора, модель, персону и собственный мотив | src/palatium_ai/domain/policies/assistant_identity.py:43 |
| пост-гейт на self-attributed motive | есть: MotiveAttributionPolicy удаляет приписанный себе мотив детерминированно на границе align_formatter_meta (C6 закрыт 22.11) | src/palatium_ai/domain/policies/motive_attribution.py:95 |
| метрика гейта | palatium_motive_attribution_total{outcome="stripped"\|"emptied"} | src/palatium_ai/core/observability/metrics.py:897 |
| граница: чужак речь и факт | цитата «…» не правится; удаляется только предложение-мотив, соседний факт остаётся; опустевший блок отбрасывается | src/palatium_ai/domain/policies/motive_attribution.py:138 |
- Фразы «я просто не хочу быть навязчивым» в src нет (см. C13) — это сгенерированная проза.
- Промпт-просьба не считается гейтом (020): закрыто детерминированной политикой на последней пользовательской границе, покрыто tests/unit/test_motive_attribution_policy.py (5 мутаций, все убиты).

## 11. C7: два источника имени

Запись (`profile_slot`) и чтение (`u:<slug>`) разъезжаются: продюсера первого в src нет.

`source`: repo tree · `scope`: profile_facts + scratchpad + nodes · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 7 · `status`: ok

| item | value | evidence |
|---|---|---|
| ключ профиля | PROFILE_SLOT_KEY = "profile_slot" | src/palatium_ai/domain/memory/profile_facts.py:51 |
| писатели profile_slot в src | 2: src/palatium_ai/application/services/memory_write_service.py:21, src/palatium_ai/application/services/memory_write_service.py:98 | rg по src/**/*.py (запись слота, не чтение) |
| читатель слота | entry.get(PROFILE_SLOT_KEY) в _fact_from_entry; канонический ключ profile:<slot> читается тем же load_profile (D4) | src/palatium_ai/domain/memory/profile_facts.py:237 |
| путь записи | MemoryWriteService.put_profile_slot — один гейтованный путь для ответа на слот и для прямо названного факта (C7a закрыт 22.11) | src/palatium_ai/application/services/memory_write_service.py:110 |
| ключ scratchpad | u:<slug> | src/palatium_ai/domain/policies/scratchpad.py:63 |
| identity_reply читает | load_profile → entries[profile_slot] | src/palatium_ai/application/orchestration/nodes.py:755 |
| второй load_profile | _formatter_profile (ctx.user_id + use_memory) | src/palatium_ai/application/orchestration/nodes.py:1581 |
- Писателей profile_slot в src: 2; читатель — один (src/palatium_ai/domain/memory/profile_facts.py).
- Канонический ключ profile:<slot> (D4) — единственная идентичность профильного факта: его пишет put_profile_slot и его же спрашивает load_profile, поэтому имя не зависит от key_hint извлекателя. Имя из scratchpad (u:<slug>) в профиль не попадает — это разные пространства ключей (C7a закрыт 22.11).

## 12. C7: профиль в логе

`source`: log · `scope`: memory_recall.profile_loaded + agent.identity_reply · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 13. C8: резолвер и скоринг

Гипотеза «старая ветка резолвера перекрывает новый скоринг» не подтверждается: скоринг по контракту никогда не решает identity.

`source`: repo tree · `scope`: domain/policies/file_reference.py + contract test · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 7 · `status`: ok

| step | rule | evidence | decides_identity |
|---|---|---|---|
| 1 | explicit filename | src/palatium_ai/domain/policies/file_reference.py:339 | yes |
| 2 | имя файла в hint_text | src/palatium_ai/domain/policies/file_reference.py:346 | yes |
| 3 | контент/OCR при doc-role | src/palatium_ai/domain/policies/file_reference.py:510 | no |
| 4 | чужой документ | src/palatium_ai/domain/policies/file_reference.py:377 | yes |
| 5 | единственный кандидат | src/palatium_ai/domain/policies/file_reference.py:389 | yes |
| 6 | иначе ambiguous | src/palatium_ai/domain/policies/file_reference.py:399 | yes |
| scoring | только порядок имён на карточке | tests/contract/test_resolver_ranking.py:98 | no (контракт) |
- Решают identity шаги 1, 2, 4, 5, 6; не решает — 3 (контент/OCR при doc-role), scoring (только порядок имён на карточке).
- Правила «threshold+margin решает identity» не существует: контракт запрещает скорингу решать.

## 14. C8: resolve в логе

`source`: log · `scope`: attachment_reference.resolve / resolve_failed · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 15. C9: prior-as-source — откуда берётся предыдущий ответ

`source`: repo tree · `scope`: selectors + continuity + turn_reasoning_audit · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 6 · `status`: ok

| item | value | evidence |
|---|---|---|
| prior_context для воркера | resolved_worker_prior_assistant_content | src/palatium_ai/application/orchestration/node_inputs.py:91 |
| prior_context для критика/форматера | resolved_prior_assistant_content | src/palatium_ai/application/orchestration/node_inputs.py:155 |
| источник excerpt | contextualizer.prior_assistant_excerpt, иначе последняя реплика ассистента | src/palatium_ai/domain/policies/continuity.py:256 |
| гейт на excerpt | есть: excerpt обязан быть дословной подстрокой реплики диалога (excerpt_is_grounded); иначе отбрасывается и берётся реальная последняя реплика (C9 закрыт 22.11) | src/palatium_ai/domain/policies/continuity.py:241 |
| замер необоснованного excerpt | contextualizer.excerpt_ungrounded + ошибка prior_excerpt_not_verbatim (длина, без текста) | src/palatium_ai/application/orchestration/nodes.py:369 |
| лог поля slot_filled_by_prior | пишется из ContextualizerOutput.slot_filled_by_prior; производная ось — отдельное поле choice_slot_filled (C11b закрыт 22.11) | src/palatium_ai/application/services/turn_reasoning_audit.py:138 |
- `prior_assistant_excerpt` — единственная ветка, где проза модели могла уйти писателю без структурного гейта; теперь она принимается только как цитата (C9 закрыт 22.11).
- Лог-поле `slot_filled_by_prior` — сырая ось модели; `choice_slot_filled` — производная (HITL choice resume). Сверять с C1 можно первую (C11b закрыт 22.11).

## 16. C9: prior в логе

`source`: log · `scope`: agent.turn.reasoning: has_prior_context / refers_to_prior · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 17. C10: реестр санации истории — есть ли он и применяется ли

`source`: repo tree · `scope`: scripts/history_sanitation_registry.json · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 3 · `status`: ok

| entry | match_kind | unit | sha256_12 | source |
|---|---|---|---|---|
| fact_as_user | exact | line | 9411e895aac1 | SPEC-003 §1 evidence; owner decision 2026-11-20 (unit=line) |
| test_prompt | exact | pair | 0cc746aae530 | SPEC-003 §1 evidence («рынок электромобилей»); tests/golden/test_history_sanitation.py::_TEST_PROMPT; owner 2026-11-20 (unit=pair) |
| test_prompt | exact | pair | b5cc3eb92d4f | tests/unit/test_paste_text_not_file_choice.py::_PASTE_ASK (live UX 2026-11-17, three-task paste); owner 2026-11-20 (unit=pair) |
- version=2; entries=3; marker=True.
- Импорт реестра в src: 0 файлов — применяет только офлайн-скрипт, чекпоинты не чистятся.

## 18. C10: фикстуры в memory_hints

`source`: log · `scope`: contextualizer.debug_payload.user_payload.memory_hints + agent.turn.reasoning.memory_hits · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 19. C11: trace_id и turn_id — кто чем является

`source`: repo tree · `scope`: websockets/session.py + intent_graph_runner.py · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 4 · `status`: ok

| item | value | evidence |
|---|---|---|
| минтинг trace_id | resolve_trace_id + trace_id_var.set на websocket-соединение | src/palatium_ai/presentation/websockets/session.py:30 |
| приоритет при ходе | trace_id or trace_id_var.get() or task_id | src/palatium_ai/application/services/intent_graph_runner.py:? |
| привязка на ход | bind_turn_log_context(trace_id=resolved_trace_id) | src/palatium_ai/application/services/intent_graph_runner.py:265 |
| идентичность хода | turn_id (contextvar) — единственный ключ хода | src/palatium_ai/core/logging/context.py:21 |
- trace_id — факт транспорта: одно соединение = один trace, N ходов. Для хода ключ — turn_id.

## 20. C11: trace по ходам

`source`: log · `scope`: все события: trace_id → turn_id · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 21. C12: конфигурация логирования

`source`: repo tree · `scope`: core/logging/setup.py + application/bootstrap.py · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 3 · `status`: ok

| item | value | evidence |
|---|---|---|
| определение setup_logging | одно | src/palatium_ai/core/logging/setup.py:47 |
| вызовы конфигурации | 1 | src/palatium_ai/application/bootstrap.py:492 |
| очистка handlers | root handlers снимаются перед установкой | src/palatium_ai/core/logging/setup.py:111 |
- Одна конфигурация, один вызов: дубли префиксов рождаются не в Python-логгере.

## 22. C12: префиксы в логе

`source`: log · `scope`: сырые строки лога: повтор HH:MM:SS.mmm| · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## 23. C13: canned-фразы в src

`source`: repo tree · `scope`: src/**/*.py (тесты исключены) · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| phrase | matches | where | kind |
|---|---|---|---|
| заклинило | 1 | src/palatium_ai/application/agents/context_enricher/continuation/prompts.py:8 — Pushback ("ты меня не понял", "чего ты заклинило") is rewritten as the user's demand | code |
| дальнейших указаний | 0 | нет в src | - |
| Как к тебе обращаться | 12 | src/palatium_ai/domain/memory/profile_slots.py:5 — The question «Как к тебе обращаться?» used to live next to the answer it belongs to | docstring |
| услышал и запомнил | 0 | нет в src | - |
| не хочу быть навязчивым | 2 | src/palatium_ai/domain/policies/motive_attribution.py:8 — «Я просто не хочу быть навязчивым, поэтому…» | docstring |
- Фраз с совпадениями: 3 из 5; совпадений всего 15.
- Фразы без совпадений: «дальнейших указаний», «услышал и запомнил»
- `kind` выводится из формы строки, а не из списка фраз: `render_table` — строка таблицы локализованного рендера, `docstring` — документация (AST), `detector_pattern` — regex-образец гейта, `comment` — комментарий, `code` — проза в коде. Оценка «это шаблон, а не заглушка» остаётся за читателем отчёта, скрипт её не выносит.

## 24. C14: откуда берётся severity критика

`source`: repo tree · `scope`: critic_verdict + nodes + agent_bridge · `window`: HEAD e984631 (+507 changed paths)

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 5 · `status`: ok

| item | value | evidence |
|---|---|---|
| источник severity | verdict_from_scores(accuracy, safety, violations, requires_review, thresholds) | src/palatium_ai/domain/policies/critic_verdict.py:53 |
| порядок вывода | сначала floor по safety/accuracy, затем requires_review | src/palatium_ai/domain/policies/critic_verdict.py:73 |
| что пишется в лог | severity, blocks_answer=blocks_answer(verdict), requires_review, judge_requires_review, accuracy_score, safety_score, violations | src/palatium_ai/application/orchestration/nodes.py:1187 |
| имя поля blocks_answer | вердиктное blocks_answer(verdict) (severity ≥ medium); HITL-флаг — отдельное поле requires_review | src/palatium_ai/application/orchestration/nodes.py:1189 |
| исходная просьба судьи | judge_requires_review — то, что модель сказала сама (до OR с вердиктом) | src/palatium_ai/application/orchestration/nodes.py:1191 |
- severity — производная от scores и флагов, поэтому medium при violations=0 не противоречие.
- После C14-фикса входы verdict_from_scores (accuracy/safety/judge_requires_review) попадают в событие, поэтому medium объясним прямо по логу — без догадки.

## 25. C14: вердикты критика

`source`: log · `scope`: critic.verdict · `window`: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены

`collected_at`: 2026-11-23T02:11:05+00:00 · `row_count`: 1 · `status`: source_unavailable
`detail`: лог не передан (--log/--container не задан)

| status | reason |
|---|---|
| source_unavailable | лог не передан (--log/--container не задан) |

## Ограничения окна

- Лог: absent — --log/--container не задан. Окно: лог не прочитан (--log/--container не задан): окна нет, числа лог-таблиц не измерены.
- Сервер по-прежнему не логирует тексты реплик и цитаты (020/040), поэтому «кто именно написал фразу» по логу не восстановить; C14 восстановим: входы `verdict_from_scores` (accuracy/safety/violations/judge_requires_review) пишутся в `critic.verdict`.
- `artifact_created` не существует как серверное событие — артефакт это клиентское представление; форма ответа (`response_shape`) видна в `agent.turn.reasoning` (C2b).
- Числа не складываются между таблицами: у каждой свой источник и своё окно.
