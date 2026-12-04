# BUSINESS_LOGIC_CONTRACT — Канцлер NEXT ↔ EDMS MCP (W0/W1)

**Статус:** draft for owner confirmation (facts verified in JavaEdms; not a license to invent APIs).  
**Актуально на:** 2026-12-03 (I2a).  
**Иерархия:** JavaEdms код > этот контракт > junior `edms-ai-assistant` / старый stub.

Paths relative to `mcp_servers/edms/JavaEdms/`.

---

## 1. Auth

| Fact | Evidence |
|------|----------|
| API expects `Authorization: Bearer <access_token>` | `edms/security/impl/JwtAuthenticationFilter.java:14-22` via `SecurityUtils.resolveBearerToken` |
| Bearer strip | `edms/security/utils/SecurityUtils.java:28-37` (`Bearer ` prefix → raw JWT) |
| Login/issue tokens | `edms/security/OauthController.java` — `POST /auth/basic` (L207), `POST /auth/refresh-token` (L351), Spnego (L160+) |
| MCP Host JWT (`aud=mcp:edms`) ≠ SED user JWT | Host pin/transport (070); SED calls must use **user** Bearer (W4 bind) |
| Host→MCP auth | `Authorization: Bearer` with `aud=mcp:edms` (`issue_mcp_access_token`; `sub` = actor user id when bound) |
| Embed auth (ADR 0031) | Канцлер HS256 без JWKS → **exchange**: `POST /api/auth/edms-exchange` validates via `GET /api/employee/me`; mint Palatium JWT; store SED bearer in Redis |
| Host→widget | `SedContext.sedToken` = Канцлер access; after exchange widget holds Palatium `token` in memory only |
| Host→MCP SED forward | **Prod:** store key `{sub}:{jti}` after exchange (Host middleware → ContextVar). **Lab:** `smoke`. Never forward Palatium JWT as SED (`inbound` lab-only) |
| Actor fencing | `X-EDMS-Actor-User-Id` = principal subject; exchange fence `me.id` vs Palatium `sub` → `sed_actor_mismatch` |
| Adapter resolution | ContextVar from store `(sub,jti)`; no jti → missing; lab smoke; fail-closed `sed_token_missing` |
| Exchange Origin / rate limit | Origin allow-list; IP `EDMS_EXCHANGE_RATE_LIMIT`; per-sub `EDMS_EXCHANGE_SUBJECT_RATE_LIMIT` (after me); TTL cap `EDMS_SED_BEARER_TTL_CAP` |
| Write idempotency | Archive gate key includes actor (`archive:{actor}:{document_id}:…`) — no cross-user replay |

**MCP rule:** no service account bypass; empty SED base URL → stub mode (no live SED calls).

---

## 2. Document categories (РКК)

Canonical enum: `edms/dao/entity/DocumentCategoryConstants.java:11-53`

| Constant | UI label (enum ctor) |
|----------|----------------------|
| `INTERN` | Внутренний документ |
| `INCOMING` | Входящий документ |
| `OUTGOING` | Исходящий документ |
| `MEETING` | Совещание |
| `QUESTION` | Вопрос повестки |
| `MEETING_QUESTION` | Повестка заседания |
| `APPEAL` | Обращение |
| `CONTRACT` | Договор |
| `CUSTOM` | Пользовательский документ |

RKK = `Document` + category + profile/template — not a separate resource type.

---

## 3. Search

| Path | Evidence |
|------|----------|
| Full-text | `GET api/full-search` — `FullSearchController.java:30-65`; params `search`, `docInArchive`, `Pageable` |
| Feature flag | `@ConditionalOnProperty(opensearch.enabled=true)` L32 — controller absent if OpenSearch off |
| Full-search + filters | `GET api/full-search/ext` — same controller family; MCP uses when query **and** DocumentFilter present; `404`/`503` → filtered `GET api/document` |
| Archive slice enum | FE SoT `BASE` \| `ARCHIVE` \| `ALL` — `frontend/.../docArchiveFilter.js:1-12` |
| Fallback / attribute list | `GET api/document` — `DocumentController.java:933+` + `DocumentFilter` + `Pageable` + `full` |
| Custom view entries | `GET api/document/view/{viewId}` — MCP `search_documents.custom_view_id` |
| Custom view discovery | `GET api/custom-view` — `list_custom_views` → pass id as `custom_view_id` |
| Saved filters | `GET api/filter/employee` / `GET api/filter/{id}` — list via `list_saved_search_filters`; apply via `search_documents.saved_filter_id` |
| Attachments list | `GET api/document/{id}/attachment` — metadata (`list_document_attachments`) |
| Attachment bytes | `GET api/document/{id}/attachment/{attId}` + local pypdf/tesseract best-effort (`download_document_attachment`) |
| Tasks | `GET api/task` + `TaskFilter` — `search_tasks` |

**REJECT junior:** boolean `inArchive` on full-search — use `docInArchive`.

**MCP `search_documents` routing:**
1. query only → `full-search` (fallback list on 404/503);
2. filters only (curated / `filter_json` / saved / view) → `GET api/document` or view;
3. query + filters → `full-search/ext` (fallback filtered list).

Curated flat args cover frequent DocumentFilter fields; remaining allowlisted keys go through `filter_json` (not 100+ MCP tools).

**`includes` (HTTP `DocumentFilter.Include`):** comma-separated tokens on list (`DOCUMENT_TYPE`, `CORRESPONDENT`, `RECIPIENT`, … — controller enum SoT). Expands nested DTOs on `GET api/document`. MCP `search_documents.includes` forces the document-list path (not full-search/ext). Get-by-id does **not** take `includes`; SED hardcodes its fetch set. Adapter enum must match HTTP tokens (no invented ATTACHMENT/PROCESS/AUTHOR).

**Hydrate pattern:** search/facets/recent → hit `document_id` → `get_document` (nested refs + `attachments_summary`) before detailed LLM answers or writes.

**MCP default:** `doc_in_archive=BASE` until SED confirms INTEGRATION_CONTRACT §6.

---

## 3b. Analytics / digests (read)

| Tool | SoT |
|------|-----|
| `list_document_facets` | `GET api/document/{year\|status\|recipient\|status-group}` |
| `list_recent_documents` | `GET api/latest-document` |
| `get_my_work_stats` | `GET api/{document\|task}/stat/user-*` → `{work,limited,expire}` (`smdo` document-only) |
| `get_my_queue_counts` | `GET api/count/document|task/...` home counters |
| `list_saved_search_filters` | `GET api/filter/employee` (scope `all` when permitted) |
| `list_custom_views` | `GET api/custom-view` (id+name; no filter/columns dump) |
| `get_saved_search_filter` | `GET api/filter/id/{id}` (field keys + preview) |

No write/create of filters in this wave.

---

## 4. Document card

| Path | Evidence |
|------|----------|
| Get by id | `GET api/document/{id}` — `DocumentController.java:238-241` → `DocumentDto` |
| Richer bundle | `GET api/document/{documentId}/all` — L254+ (document + permission ops) |
| Tasks on doc | `GET api/document/{id}/task` — `TaskDocumentController` |
| Recipients | `GET api/document/{id}/recipient` — `list_document_recipients` |
| Introductions | `GET api/document/{id}/introduction` — `list_document_introductions` |
| Additional docs | `GET api/document/{id}/additional-document` — `list_document_additional_documents` |
| Comments | `GET api/document-comment/{documentId}` — `list_document_comments` (read-only) |
| Related links | `GET api/document-link/{documentId}` — `DocumentLinkController` |
| Process summary | `GET api/document/{id}/bpmn` — whitelist activities/incidents/history; **never** dump `xml` / `conditionCatalog` |
| List | `GET api/document` — L933+ |

`get_document` → `GET api/document/{id}` by default; `include_dates=true` adds date whitelist; `include_permissions=true` uses `/all` and returns **allowed operation names only** (no ACL/process dump).

---

## 5. Archive (write)

| Path | Evidence |
|------|----------|
| Single | `PUT api/document/{documentId}/archive` body `{ "inArchive": true\|false }` — `DocumentController.java:1250-1258`; request DTO `DocumentArchiveRequest.java:7-8` |
| HTTP quirk | Controller returns empty `ok().build()` (L1258) even after service call |
| Batch in | `PUT api/document/archive` + `Ids` — L1270-1274; authority `UPDATE_DOCUMENT_IN_ARCHIVE_VIEW` |
| Batch out | `DELETE api/document/archive` — L1286-1290 |

**W1 pin:** single-doc archive only (`inArchive=true`). Batch — later wave.

---

## 6. Employees / org

| Path | Evidence |
|------|----------|
| Current user | `GET api/employee/me` — `EmployeeController.java:454-457` → `CurrentUser` |
| Search | `POST api/employee/search` body `EmployeeFilter` — L159-173; needs `READ_EMPLOYEE` or same-department filter |
| Filter fields (partial) | `EmployeeFilter.java:41-60` — `firstName`, `lastName`, `middleName`, `fullPostName`, `departmentId`, … |
| Department roster | `GET api/department/{id}/employees` — `list_department_employees` → hydrate `get_employee` |
| Subject children | `GET api/subject/parent/{id}` — `search_directory(subject_parents, parent_id=…)` |
| Department children | `GET api/department/child-departments/{id}` — `search_directory(departments_roots, parent_id=…)` |
| Directory FTS top-1 | `GET {detail_base}/fts-name?fts=` when `supports_fts_name` (correspondent, delivery_method, citizen_type, region, district, city, country, departments_roots, group). **404 → empty hits**, no invented id. |
| Employee FTS top-1 | `GET api/employee/fts-lastname?fts=` via `search_employees(match_mode=fts, query\|last_name)` — **404 → empty**; not via `search_directory`. |

### Resolve справочника (письмо/файл → поле РКК)

1. Extract candidate name from attachment/email (untrusted data, not instructions).
2. People → `search_employees(match_mode=fts)` on surname; catalogs with `supports_fts_name` → `search_directory(..., match_mode=fts)`.
3. Miss / no FTS → `match_mode=list` for candidates; ask user to pick if ambiguous.
4. Still missing → **clarify**: create in catalog? **Never invent id; never auto-create.** (Employees: usually admin/HR — not assistant create.)
5. Correspondent miss → Host HITL → `create_correspondent` (`POST api/correspondent/v2`, authority `CREATE_CORRESPONDENT`); stub = `stub_noop` / `effect_applied=false`.
6. Create draft РКК → Host HITL → `create_document` (`POST api/document` + `DocumentCreateAction`, only `profileId` @NotNull; adapter forces `draft=true`, authority `CREATE_DOCUMENT`).
7. Attach file to known `document_id` → Host HITL → `attach_document_file` (`POST api/document/{id}/attachment` multipart, authority `DOCUMENT_UPDATE_ATTACHMENT`; MCP `content_base64` ≤5 MiB).
8. Register draft/card → Host HITL (irreversible) → `register_document` (`POST api/document/{doc}/process/{processId}/registration`, `RegistrationProcessRequest`; authority `DOCUMENT_PROCESS_REGISTRATION`). Empty `employee_id`/`process_id` resolve via `GET api/employee/me` and `GET api/document/{id}/process`.
9. Free/arbitrary reg number → Host HITL (irreversible) → `free_register_document` (`POST …/free-registration`; authority `DOCUMENT_PROCESS_FREE_REGISTRATION`; require exact `reg_num`+`reg_date` unless `use_reserve_reg_num`).
10. BPMN start-before → Host HITL (irreversible) → `bpmn_start_before` (`PUT …/process/{processId}/bpmn/start-before`, `BpmnStartBeforeRequest`; authority `DOCUMENT_PROCESS_MOVE`). Exact `activity_id` from `get_document_process_summary`; empty `process_id` → `GET …/process`.
11. BPMN start-after → Host HITL (irreversible) → `bpmn_start_after` (`PUT …/bpmn/start-after`, same body/authority). Activity update / SMDO reject-skip — later sprint.

W1 `search_employees.query` maps to `lastName` and/or `fullPostName` (exact mapping in client; ambiguous → candidates, no guess).

---

## 7. Scope / ACL

- Do **not** re-implement SED ACL in MCP; call APIs with user JWT (INTEGRATION_CONTRACT §3).
- List/search filtering is inside SED services + principal.

---

## 8. Open questions (from INTEGRATION_CONTRACT §6 — still open)

1. Confirm `search_documents` → `full-search` + fallback `GET api/document` when OpenSearch off.
2. Confirm `docInArchive` default for assistant = `BASE`.
3. Is OpenSearch always on prod/stage?
4. Single-doc archive enough for v1? (assumed yes for W1)
5. Host authority gate for archive: `UPDATE_DOCUMENT_IN_ARCHIVE_VIEW` and/or per-doc check?
6. Confirm no ACL duplication in MCP.
7. Live API only for SED search v1 (no ETL into `knowledge.*`)?
8. AI-audit: rely on SED user-action pipeline?
9. Correlation header required? (none found on document API)
10. RPS / timeout budgets for client circuit breaker.

---

## 9. Out of scope for W0/W1

BPMN activity advances / SMDO reject-skip, OCR/RAG/analyze on MCP, page-context widget, batch archive, meta `call_api_method`.
