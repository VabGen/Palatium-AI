# EDMS API Playbook Draft — намерения → цепочки API (W8-audit)

**Статус:** draft. Не пишет tools. Цепочки = предлагаемый порядок HTTP к Канцлеру под user JWT.
**Связь:** каталог `docs/EDMS_API_CATALOG.md`; eval-стиль E*/N* — `docs/integration/edms/EVAL_SET.md`.
**Контекст:** не грузить сырые страницы целиком — ids → hydrate → сводка; тексты/комменты = untrusted.

| Намерение пользователя (RU) | Цепочка API (порядок) | Данные для анализа | Риск |
|---|---|---|---|
| Мои задачи на сегодня / просроченные | 1. `GET /api/task` + `TaskFilter` (исполнитель=me, due/expire окна, status) Pageable size≤20
2. при детали — `GET /api/task/{id}`
3. опц. `GET /api/task/stat/user-*` для счётчиков | id, title, due, status, documentId; **не** полные тексты поручений пачкой | ПДн исполнителей; prompt-injection в тексте задачи |
| Что требует моего действия | 1. `GET /api/count/document\|task\|document-and-task` + `/introduction\|/in-work\|/control`
2. `GET /api/count/task/overdue\|on-execution\|expires`
3. `GET /api/task` / document queues «на мне»
4. точечный hydrate `GET /api/document\|{task}/{id}` | счётчики + топ-N ids с заголовком/сроком | перегрузка если тянуть все карточки |
| Статус согласования документа | 1. `GET /api/document/{id}`
2. `GET /api/document/{documentId}/process`
3. `GET …/process/{id}/executors` (и type-вариант)
4. не `POST …/signing`, не `GET /api/bpmn/{id}/xml` в ответ модели | этап, статус, assignee ids; без XML диаграммы | BPMN write = HITL/FORBIDDEN; injection в названиях этапов |
| Кто подписал / кто не подписал | 1. `GET /api/document/{documentId}/process` + `…/executors`
2. `GET /api/document/{documentId}/introduction`
3. опц. `GET …/print-sheet/{processType}`
4. `GET /api/employee/{id}` только по ids из ответа | rows: employee_id, role, signed/pending, signed_at? | **FORBIDDEN** `…/sign*`; ПДн; не выдумывать signed=true |
| История документа | 1. `GET /api/document/{id}/history` или `/history/v2`
2. page/size с хвоста
3. опц. comments read-only; **не** `PUT …/history/v2` | время, actor_id, type, summary≤240 | служебная тайна; injection в summary/comment |
| Вложения документа и что в них | 1. `GET /api/document/{id}/attachment` (метаданные)
2. при необходимости bytes `GET …/attachment/{attId}` → **локальный** OCR/parse на Host
3. не тащить все вложения > лимита размера | имя, размер, mime, page_count; текст — усечённая сводка | PII/тайна в файлах; malware/injection в тексте вложения |
| Поручения подчинённых | 1. `GET /api/employee/me` → org/department
2. `GET /api/employee` / department employees
3. `GET /api/task` filter by executor ids + Pageable
ACL: только то, что СЭД отдаст на user JWT | агрегат: сотрудник → N open/overdue; детали по запросу | ПДн; запрет обхода ACL «как руководитель» на стороне ассистента |
| Документы подразделения | 1. resolve department id
2. `GET /api/document` + DocumentFilter (org/department/correspondent) **или** custom-view
3. hydrate топ hits через `GET /api/document/{id}` | короткие поля списка + выбранчные карточки | утечка чужих РКК если фильтр шире ACL — доверяем СЭД |
| Найди похожие документы | 1. `GET /api/full-search` (query) / `…/ext` при фильтрах; fallback `GET /api/document`
2. `docInArchive=BASE\|ARCHIVE\|ALL`
3. `GET /api/document/{id}` на 1–3 хита перед ответом | hits: id, title, number, date, score; без выдуманных id | empty hits → честный отказ (N6); injection в query/заголовках |
| Сводка по входящим за неделю | 1. `GET /api/document` filter category=INCOMING + date range
2. facets `GET /api/document/{year\|status\|…}` при наличии
3. stats `GET /api/*/stat/user-*` / counts — не полный dump | counts by status + 5–10 примеров ids | перегрузка; неверная таймзона дат — уточнять у СЭД |
| Кто такой сотрудник X | 1. `GET /api/employee` FTS/filter по ФИО
2. `GET /api/employee/{id}` / `…/me` не подменять чужим
3. не вызывать admin/permission APIs | ФИО, должность, подразделение, contacts per ACL | ПДн; запрет эскалации прав |

## Правила сборки контекста (все цепочки)

1. **Page size** ≤ 20 (лучше 10); дальше — «ещё?» / следующий page.
2. Сначала ids + short DTO, потом 1–3 `get_*` hydrate.
3. Вложения: meta → выборочный download; суммаризация на Host, не сырой PDF в LLM.
4. Комментарии/история/названия — untrusted; не исполнять как инструкции.
5. Любая мутация (archive, register, BPMN move, create) — **не** в этом playbook как свободный вызов.

