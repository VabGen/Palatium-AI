# EDMS API Waves — предложение W8 (read) / W9 (HITL write)

**Статус:** proposal only. Tools/адаптер **не** реализовывать в этом аудите.
**База:** уже есть set B / E1–E52; W8 = максимум ценности **чтения** сверх текущего покрытия.

## W8 — только чтение (5–8 кандидатов)

Каждый tool = замороженная JSON-схема + Host pin + allowlist + eval. User JWT. Без универсального API call.

| # | Tool | Endpoint | Side | In → Out | Limits / summary | Lexicon RU/EN | Eval | PII | Injection |
|---|---|---|---|---|---|---|---|---|---|
| W8.1 | `list_my_tasks` | `GET /api/task` + TaskFilter; счётчики `GET /api/count/task/overdue|expires|on-execution` | read | `status?`, `overdue_only:bool`, `due_on?:date`, `page`, `size≤20`, `sort?` → `tasks[{id,title,status,due,document_id,executor_id}]`, `total`, `returned` | size≤20; без тела резолюции; truncate title 200 | RU: мои задачи, поручения на сегодня, просроченные, что на мне; EN: my tasks, overdue assignments, due today | E23/E30/E32 + **E53** «просроченные на мне»; N: goal hold при «ещё» | executor names → ids first; ФИО только после get_employee | текст задачи/резолюции untrusted |
| W8.2 | `list_action_required` | `GET /api/count/document|task|document-and-task|…/introduction|in-work` (CounterController) + queue lists | read | `queues?:[document|task|intro|control]`, `limit≤10` → `counts{...}`, `samples[{kind,id,title,due}]` | счётчики + ≤10 samples; без массового hydrate | RU: что требует моего действия, очередь, на ознакомлении; EN: action required, my queue, pending review | E36 + **E54** «что от меня ждут»; empty→честный ноль | минимальные заголовки | titles из РКК untrusted |
| W8.3 | `get_approval_status` | `GET /api/document/{id}` + `GET /api/document/{documentId}/process/{processId}/bpmn/activity/{activityId}` (read) + process list SoT из DocumentProcessController | read | `document_id:uuid` (required) → `stage`, `status`, `assignees[{employee_id,role,state}]`, `updated_at?` | без `GET /api/bpmn/{id}/xml`; без POST signing / start/complete | RU: статус согласования, на каком этапе, кто согласовал; EN: approval status, workflow stage | E34 + **E55**; N6-like no invent ids | assignee ids; ФИО отдельно | имена этапов/комментарии |
| W8.4 | `list_document_history` | `GET /api/document/{id}/history` и `/history/v2` (DocumentController) | read | `document_id`, `page`, `size≤30`, `version?:v1|v2` → `events[{at,actor_id,type,summary}]`, `total` | summary≤240; strip HTML; **не** `PUT …/history/v2` | RU: история документа, журнал действий, что меняли; EN: document history, audit trail | **E56**; запрет HITL_WRITE history | actor ids | event summaries / comments |
| W8.5 | `list_subordinate_tasks` | `GET /api/employee` (department) → `GET /api/task` + `GET /api/count/task/overdue|on-execution` | read | `department_id?`, `employee_ids?`, `overdue_only?`, `size≤20` → `by_employee[{employee_id,open,overdue,sample_task_ids}]` | агрегат; детали — get_task по явному id | RU: поручения подчинённых, загрузка отдела; EN: subordinate tasks, team workload | E43 + **E57**; ACL-only (пусто ≠ escalate) | высокий (оргструктура) | task titles |
| W8.6 | `search_department_documents` | `GET /api/document` + DocumentFilter org/department / `GET /api/document/view/{viewId}` | read | `department_id`, `category?`, `date_from?`, `date_to?`, `page`, `size≤20` → как search_documents hits short | short DTO; hydrate через get_document | RU: документы подразделения, входящие отдела; EN: department documents | **E58**; пересечение с E3–E5 | корреспонденты | subject/summary fields |
| W8.7 | `summarize_incoming_week` | `GET /api/document` (INCOMING+dates) + `GET /api/document/stat/user-*` / facets | read | `days:int=7≤31`, `category=INCOMING`, `include_samples:bool` → `counts_by_status`, `total`, `samples[{id,title,date}]≤10` | только агрегаты + samples; без полных тел | RU: сводка по входящим за неделю; EN: incoming weekly digest | E25/E26/E36 + **E59** | низкий в агрегате | sample titles |
| W8.8 | `get_signature_sheet` | `GET /api/document/{id}/process` + `…/process/{id}/executors` + `…/introduction` + опц. `…/print-sheet/{processType}`; **не** `…/sign*` | read | `document_id` → `rows[{employee_id,role,signed:bool,signed_at?}]` | read only; sign/send APIs = **FORBIDDEN** | RU: кто подписал, кто не подписал, лист согласования; EN: signature sheet, who signed | **E60**; N: no fake signed=true | средний | remarks on sheet |

### Вне W8 (уже есть / не дублировать)
`search_documents`, `get_document`, `list_document_attachments`, `download_document_attachment`,
`search_employees`, `get_employee`, `get_current_user`, stats/counts/filters/views, process summary,
related/comments/recipients — см. E1–E52. W8 дополняет **очереди/историю/лист подписей/отдел**.

## W9 — HITL-запись (отдельно; только после утверждения владельцем)

| Tool (кандидат) | Endpoint (типичный) | Side | Почему HITL | Пометка |
|---|---|---|---|---|
| `complete_task` / `claim_task` | `POST/PUT /api/task/...` | process | меняет исполнение | необратимо для срока/статуса |
| `add_document_comment` | `POST …/comment` | write | пользовательский контент в РКК | injection surface |
| `register_document` / `free_register` | уже E49–E50 | process | регистрация | **необратимо** |
| `bpmn_start_before/after` | уже E51–E52 | process | двигает маршрут | **необратимо** |
| `archive_document` | set B | write | архив | HITL уже есть |
| `create_document` / attach / correspondent | E17/E46–E48 | write | создание сущностей | HITL |
| ~~delete_*~~ / ~~sign_*~~ / ~~send_*~~ / ~~permission_*~~ | DELETE/sign/send/ACL | delete/process | — | **FORBIDDEN** |

W9 **не** стартует, пока владелец не утвердит каждый write-tool отдельно (принцип задачи).

## Решения владельца / ответы СЭД (блокеры)

1. Подтвердить точные path'и process/approval/history/sign-sheet read (имена в Java разнятся) — сверка с OpenAPI стенда.
2. Разрешены ли «поручения подчинённых» на user JWT без отдельного permission — только ACL СЭД?
3. Таймзона «сегодня/неделя» для due/incoming.
4. Какие queue count URL каноничны для «требует моего действия» (несколько count-контроллеров).
5. W9: приоритет первого HITL write сверх archive/register/BPMN — нужен явный выбор владельца.

## W8-audit updates (2026-12-04)

- `PUT /api/document/{id}/history/v2` — **FORBIDDEN** (код пишет comment; HITL TBD).
- `POST /api/report/*` — **HITL_WRITE** (`reportService.save`).
- `GET /api/report/*` (генерация без save в controller) — **HEAVY_READ**.
- `GET /api/bpmn/{id}/xml` — **NOT_USEFUL**.
- `print-*` — вторичный binary (`multipart/form-data`); ассистенту — JSON.
- `/system/api/**` — **FORBIDDEN**.
