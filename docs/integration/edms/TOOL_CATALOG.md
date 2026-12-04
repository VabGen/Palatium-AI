# TOOL_CATALOG — EDMS MCP W1 (closed set B)

**Актуально на:** 2026-12-03 (I2a).  
**Onboarding order (070):** frozen schema → `PlatformToolPin` → Researcher `allowed_tools` → gateway allowlist → adapter registration.

| Tool | Side effect | HITL | SoT endpoint | Host pin |
|------|-------------|------|--------------|----------|
| `get_current_user` | read | no | `GET api/employee/me` | `mcp:edms.get_current_user` |
| `search_documents` | read | no | `full-search` / `full-search/ext` / filtered `api/document` (+ optional `includes`) / view / saved | `mcp:edms.search_documents` |
| `get_document` | read | no | `GET api/document/{id}` (nested refs whitelist; optional `/all` ops) | `mcp:edms.get_document` |
| `search_employees` | read | no | `POST api/employee/search`; `match_mode=fts` → `GET api/employee/fts-lastname` | `mcp:edms.search_employees` |
| `get_employee` | read | no | `GET api/employee/{id}` (+ optional `/role` `/group`) | `mcp:edms.get_employee` |
| `list_directories` | read | no | local registry (no SED I/O) | `mcp:edms.list_directories` |
| `search_directory` | read | no | list `GET api/<path>` (+ `parent_id`); `match_mode=fts` → `{base}/fts-name?fts=` top-1 | `mcp:edms.search_directory` |
| `get_directory_item` | read | no | `GET {detail_base}/{item_id}` (employees* → get_employee) | `mcp:edms.get_directory_item` |
| `list_department_employees` | read | no | `GET api/department/{id}/employees` | `mcp:edms.list_department_employees` |
| `list_document_attachments` | read | no | `GET api/document/{id}/attachment` (metadata only) | `mcp:edms.list_document_attachments` |
| `download_document_attachment` | read | no | `GET api/document/{id}/attachment/{attId}` + local text/OCR extract | `mcp:edms.download_document_attachment` |
| `search_tasks` | read | no | `GET api/task` + HTTP TaskFilter | `mcp:edms.search_tasks` |
| `get_task` | read | no | `GET api/document/{docId}/task/{id}` (+ optional `/all`) | `mcp:edms.get_task` |
| `list_document_tasks` | read | no | `GET api/document/{id}/task` | `mcp:edms.list_document_tasks` |
| `list_related_documents` | read | no | `GET api/document-link/{documentId}` | `mcp:edms.list_related_documents` |
| `get_document_process_summary` | read | no | `GET api/document/{id}/bpmn` (whitelist; strip xml/catalog) | `mcp:edms.get_document_process_summary` |
| `list_document_facets` | read | no | `GET api/document/{year\|status\|recipient\|status-group}` | `mcp:edms.list_document_facets` |
| `list_recent_documents` | read | no | `GET api/latest-document` | `mcp:edms.list_recent_documents` |
| `list_saved_search_filters` | read | no | `GET api/filter/employee` (or all) | `mcp:edms.list_saved_search_filters` |
| `list_custom_views` | read | no | `GET api/custom-view` → `search_documents.custom_view_id` | `mcp:edms.list_custom_views` |
| `get_saved_search_filter` | read | no | `GET api/filter/id/{id}` | `mcp:edms.get_saved_search_filter` |
| `list_document_recipients` | read | no | `GET api/document/{id}/recipient` | `mcp:edms.list_document_recipients` |
| `list_document_introductions` | read | no | `GET api/document/{id}/introduction` | `mcp:edms.list_document_introductions` |
| `list_document_additional_documents` | read | no | `GET api/document/{id}/additional-document` | `mcp:edms.list_document_additional_documents` |
| `list_document_comments` | read | no | `GET api/document-comment/{documentId}` | `mcp:edms.list_document_comments` |
| `get_my_work_stats` | read | no | `GET api/{document\|task}/stat/user-*` | `mcp:edms.get_my_work_stats` |
| `get_my_queue_counts` | read | no | `GET api/count/document|task/...` | `mcp:edms.get_my_queue_counts` |
| `archive_document` | write | **yes** (irreversible) | `PUT api/document/{id}/archive` `{inArchive:true}` (+ optional `idempotency_key`) | `mcp:edms.archive_document` |
| `create_correspondent` | write | **yes** | `POST api/correspondent/v2` `{correspondent:{name,code,type:NORMAL}}` | `mcp:edms.create_correspondent` |
| `create_document` | write | **yes** | `POST api/document` `{profileId, draft:true, …}` (`DocumentCreateAction`) | `mcp:edms.create_document` |
| `attach_document_file` | write | **yes** | `POST api/document/{id}/attachment` multipart (`DOCUMENT_UPDATE_ATTACHMENT`) | `mcp:edms.attach_document_file` |
| `register_document` | write | **yes** (irreversible) | `POST api/document/{doc}/process/{processId}/registration` (`RegistrationProcessRequest`) | `mcp:edms.register_document` |
| `free_register_document` | write | **yes** (irreversible) | `POST …/free-registration` (`FreeRegistrationProcessRequest`) | `mcp:edms.free_register_document` |
| `bpmn_start_before` | write | **yes** (irreversible) | `PUT …/bpmn/start-before` (`BpmnStartBeforeRequest`) | `mcp:edms.bpmn_start_before` |
| `bpmn_start_after` | write | **yes** (irreversible) | `PUT …/bpmn/start-after` (`BpmnStartBeforeRequest`) | `mcp:edms.bpmn_start_after` |

## Description contract (every tool)

1. What / when / when **not** / what to pass next.
2. RU + EN vocabulary (capability index).
3. Lists: `total` / `returned` / `truncated`.
4. `next_steps[]` with tool names.
5. Empty hits ≠ invented ids.

## Live capability binding (post-W7)

- Closed lexicon SoT: `domain/mcp/edms_lexicon.py` (EVAL morphological forms; appended to adapter descriptions).
- `MCPCapabilityIndex.resolve_best` may prefer among **already-scored** EDMS tools only:
  - UUID + archive-write verbs → `archive_document`
  - UUID + BPMN start-after / «после этапа» cues → `bpmn_start_after`
  - UUID + BPMN start-before / «верни на этап» cues → `bpmn_start_before`
  - UUID + free/arbitrary/reserved register cues → `free_register_document`
  - UUID + register verbs → `register_document`
  - UUID + attach-upload verbs → `attach_document_file`
  - UUID + attachment download/list cues → `download_document_attachment` / `list_document_attachments`
  - UUID + related/process/doc-tasks/recipients/intro/add-docs/comments cues → matching card satellites
  - UUID → `get_document`
  - archive-write without UUID when search also scored → `search_documents` first
  - department roster cues → `list_department_employees`; else employee / task / directory search
  - queue/work-stats / recent / saved-filter / custom-view cues → matching analytics tools
- Never invents a binding from zero lexical overlap.
- Tests: `tests/unit/test_edms_ru_capability_binding.py`.

## Playbook resource

URI: `edms://playbook` — intent → tool chain (see adapter `resources/playbook.py`).

## Write-path contracts (W3+)

- Host HITL required (`requires_hitl`) — MCP never replaces Host gate.
- `archive_document`: `irreversible=true`; live `status=archived` + `effect_applied=true` only after SED 2xx.
- `create_correspondent`: `irreversible=false`; live `status=created` + `correspondent_id` + `effect_applied=true` only after SED 2xx.
- `create_document`: `irreversible=false`; adapter **forces** `draft=true`; live `status=created` + `document_id` after SED 2xx; `profile_id` from `search_directory(doc_profile)`.
- `attach_document_file`: `irreversible=false`; `content_base64` decoded ≤5 MiB; live `status=attached` + `attachment_id` after SED 2xx.
- `register_document`: `irreversible=true`; live `status=registered` after SED 2xx (often 204); empty employee/process → resolve `employee/me` + `GET …/process`.
- `free_register_document`: `irreversible=true`; live `status=free_registered`; requires exact `reg_num`+`reg_date` unless `use_reserve_reg_num`.
- `bpmn_start_before`: `irreversible=true`; live `status=bpmn_started_before`; requires exact `activity_id` from process summary; empty `process_id` → `GET …/process`.
- `bpmn_start_after`: `irreversible=true`; live `status=bpmn_started_after`; same body/resolve rules as start-before.
- Stub: `status=stub_noop` + `effect_applied=false` (no fake Канцлер success).
- Idempotency: actor-scoped key + optional `idempotency_key` → one write; replay flagged `idempotent_replay`.
- Host: after HITL approve, resume carries `card_id`; Researcher injects it into empty
  `idempotency_key` when the tool schema declares that property (`domain/mcp/hitl_idempotency.py`).
- Deny stubs: `__missing__` / `__forbidden__` → structured error, not success.

## Read-path contracts (W2)

- Empty SED page → `hits=[]`, `truncated=false`, **no invented ids**.
- `401` / `403` → structured `{error, code, hint}` (search does **not** fall back after deny).
- OpenSearch absent (`404`/`503` on full-search) → fallback `GET api/document` only.
- Stub drills: query `__empty__`; document ids `__missing__` / `__forbidden__`.
- Page size clamped to ≤50 (`client/normalize.clamp_page_size`).

## Cutover (W5)

- Public module: `mcp_servers.edms.edms_mcp_server` → `edms_adapter.server` (same `app`/`mcp`).
- Host pins / gateway allowlist / registered tool names must stay identical (set B).
- Compose `mcp-edms` wires `EDMS_BASE_URL` / `EDMS_HTTP_TIMEOUT_SECONDS` / `EDMS_USER_BEARER` (empty base = stub).
- Optional `mcp-gateway-edms` (`MCP_UPSTREAM_URL=http://mcp-edms:8080`) forwards `X-EDMS-*` to adapter.

## Auth bind (W4)

- Host→MCP: `Authorization` JWT `aud=mcp:edms`, `sub`=actor (never the Канцлер SED JWT).
- Host→adapter SED: `X-EDMS-User-Bearer` + `X-EDMS-Actor-User-Id` (not tool args).
- **Prod / staging:** `EDMS_SED_BEARER_SOURCE=store` — SED bearer from Redis
  `edms:sed_bearer:{sub}:{jti}` after exchange; Host resolves by principal `sub`+`jti`
  (no jti / miss → fail-closed `sed_token_missing`). Startup refuses `smoke`/`inbound`
  and non-empty `EDMS_USER_BEARER`.
- **Lab / development:** `smoke` (`EDMS_USER_BEARER`) or `inbound` allowed for CI/SSO tests only.
- Archive idempotency key is actor-scoped.

## Scenarios (W6)

- Eval SoT: `domain/mcp/edms_eval_cases.py` (see EVAL_SET.md).
- Host must treat EDMS `hits` without platform `hit_count` as real evidence (`mcp_payload_is_empty`).

## Harden (W7)

- `get_document` / `get_current_user` return **summarized** cards (no process history / full summary dump).
- Audit params: whitelist only; queries → `query_chars` + `query_sha16` (never raw query/bearer).
- SED upstream consecutive-failure circuit (`EDMS_CIRCUIT_*`); 5xx/timeouts trip; 401/403/404 do not.
- Title/name truncation via `EDMS_TITLE_MAX_CHARS` (default 160).

## Explicitly not in W1–W5

`update_*`, BPMN activity advance / start-before|after, SMDO reject-skip, Host attachment-connector import (501), batch archive, page_context tools. Full DocumentFilter via `filter_json` (not 100+ flat MCP fields).
