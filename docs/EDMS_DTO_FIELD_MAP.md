# EDMS DTO field map (W1 wire-subset)

**Status:** facts from JavaEdms (+ FE for `DocArchiveStatus` values).  
**Paths:** relative to `mcp_servers/edms/JavaEdms/` unless noted.  
**Rule:** a Python field without a Java (or FE) evidence row must not exist on the model.

---

## CurrentUser → `edms_adapter.models.user.CurrentUser`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий | подтверждено записанным ответом |
|-------------|----------|---------------------------|--------------|-------------|----------------------------------|
| `id` | `id` | `edms/controller/response/CurrentUser.java:18` | yes | UUID employee id | нет |
| `first_name` | `firstName` | `CurrentUser.java:20` | no | | нет |
| `last_name` | `lastName` | `CurrentUser.java:21` | no | | нет |
| `middle_name` | `middleName` | `CurrentUser.java:22` | no | | нет |
| `full_post_name` | `fullPostName` | `CurrentUser.java:23` | no | | нет |
| `department_id` | `departmentId` | `CurrentUser.java:28` | no | | нет |
| `department_name` | `departmentName` | `CurrentUser.java:29` (+ set from dept L76-78) | no | string, not nested `department` | нет |
| `roles` | `roles` | `CurrentUser.java:26` | no | `Set<UUID>` role ids — **not** authority strings | нет |
| `authorities` | `authorities` | `CurrentUser.java:35` | no | `Collection<? extends GrantedAuthority>`; `Permission.getAuthority()` L450 | нет |

Endpoint: `GET api/employee/me` — `EmployeeController.java:454-457` (per BUSINESS_LOGIC_CONTRACT §6).

---

## DocumentCard → `edms_adapter.models.document.DocumentCard`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий | подтверждено записанным ответом |
|-------------|----------|---------------------------|--------------|-------------|----------------------------------|
| `id` | `id` | `edms/dto/model/DocumentDto.java:31` | yes | | нет |
| `reg_number` | `regNumber` | `DocumentDto.java:67` | no | | нет |
| `short_summary` | `shortSummary` | `DocumentDto.java:90` | no | UI «Заголовок» | нет |
| `doc_category_constant` | `docCategoryConstant` | `DocumentDto.java:36` | no | enum `DocumentCategoryConstants` | нет |
| `status` | `status` | `DocumentDto.java:60` | no | `DocumentStatus` → wire `str` | нет |
| `create_date` | `createDate` | `DocumentDto.java:40` | no | Instant | нет |
| `reg_date` | `regDate` | `DocumentDto.java:77` | no | Instant | нет |
| `organization_id` | `organizationId` | `DocumentDto.java:33` | no | org **id**, not display name | нет |

Endpoint: `GET api/document/{id}` — `DocumentController.java:238-241`.

**Not on model:** `inArchive` — **absent** from `DocumentDto` / `DocumentShort` (grep). Archive is filter `docInArchive`, not a card flag. Closest signal: `status=ARCHIVE` (`DocumentStatus.java:142`).

---

## DocumentHit → `edms_adapter.models.document.DocumentHit`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий | подтверждено записанным ответом |
|-------------|----------|---------------------------|--------------|-------------|----------------------------------|
| `id` | `id` | `DocumentDto.java:31` / `DocumentShort.java:15` / `OpenSearchDto.java:21` | yes | full-search converts OS → DocumentDto | нет |
| `short_summary` | `shortSummary` | `DocumentDto.java:90` / `DocumentShort.java:31` / `OpenSearchDto.java:40` | no | | нет |
| `reg_number` | `regNumber` | `DocumentDto.java:67` / `DocumentShort.java:28` / `OpenSearchDto.java:31` | no | | нет |
| `status` | `status` | `DocumentDto.java:60` / `DocumentShort.java:34` / `OpenSearchDto.java:23` | no | | нет |
| `doc_category_constant` | `docCategoryConstant` | `DocumentDto.java:36` / `DocumentShort.java:19` / `OpenSearchDto.java:25` | no | | нет |

Full-search envelope: `FullSearchService.search` → `SliceDto<DocumentDto>` — `FullSearchService.java:13`; controller `FullSearchController.java:57-63`.  
Fallback list: `findAllShort` → short models — `DocumentController.java:964-967` + `DocumentShort.java`.

**Not on model:** `score` — OpenSearch `_score` is **not** copied in `OpenSearchDto.convert` (`OpenSearchDto.java:1160+`); not a `DocumentDto` field.

---

## EmployeeHit → `edms_adapter.models.employee.EmployeeHit`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий | подтверждено записанным ответом |
|-------------|----------|---------------------------|--------------|-------------|----------------------------------|
| `id` | `id` | `edms/dto/model/EmployeeDto.java:26` | yes | | нет |
| `last_name` | `lastName` | `EmployeeDto.java:37` | no | filter L44 | нет |
| `first_name` | `firstName` | `EmployeeDto.java:35` | no | filter L42 | нет |
| `middle_name` | `middleName` | `EmployeeDto.java:39` | no | filter L46 | нет |
| `full_post_name` | `fullPostName` | `EmployeeDto.java:48` | no | filter L54 | нет |
| `department` | `department` | `EmployeeDto.java:58` | no | nested `DepartmentDto` | нет |
| `department.name` | `name` | `DepartmentDto.java:35` | no | | нет |

Endpoint: `POST api/employee/search` → `SliceDto<EmployeeDto>` — `EmployeeController.java:159-173`.  
Filter body fields used by W1 client: `EmployeeFilter.java:41-60`.

---

## SliceDto → `edms_adapter.models.common.SliceDto`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий | подтверждено записанным ответом |
|-------------|----------|---------------------------|--------------|-------------|----------------------------------|
| `content` | `content` | `edms/dto/model/SliceDto.java:18` | no (default `[]`) | | нет |
| `number` | `number` | `SliceDto.java:11` | no | | нет |
| `size` | `size` | `SliceDto.java:13` | no | | нет |
| `number_of_elements` | `numberOfElements` | `SliceDto.java:15` | no | | нет |
| `has_next` | `hasNext` | `SliceDto.java:17` | no | | нет |

**No `totalElements`** on SliceDto (unlike Spring `Page`).

---

## DocumentArchiveRequest → `edms_adapter.models.document.DocumentArchiveRequest`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий |
|-------------|----------|---------------------------|--------------|-------------|
| `in_archive` | `inArchive` | `edms/controller/request/DocumentArchiveRequest.java:7-8` | yes | `@NotNull Boolean` |

---

## SearchEnvelope → `edms_adapter.models.document.SearchEnvelope`

| python-поле | JSON-имя | Java-источник файл:строка | обязательное | комментарий |
|-------------|----------|---------------------------|--------------|-------------|
| `hits` | `hits` | Host TOOL_CATALOG / EVAL_SET (not Java) | yes | MCP tool output |
| `total` | `total` | Host contract | yes | |
| `returned` | `returned` | Host contract | yes | |
| `truncated` | `truncated` | Host contract | yes | |

---

## Constants (not model fields)

| Symbol | Values / evidence |
|--------|-------------------|
| `DocArchiveStatus` | `BASE` \| `ARCHIVE` \| `ALL` — FE `frontend/src/constants/content/directories/filter/docArchiveFilter.js:1-12` (Java `report.common.DocArchiveStatus` **missing** in tree) |
| `DocumentCategory` | 9 names — `edms/dao/entity/DocumentCategoryConstants.java:11-53` |
| `DOCUMENT_STATUS_KNOWN` | enum names — `DocumentStatus.java:8-152` (wire type remains `str`) |
| `W1_PERMISSIONS` | `UPDATE_DOCUMENT_IN_ARCHIVE_VIEW` L27, `READ_EMPLOYEE` L35, `READ_ALL_ORGANIZATION_DOCUMENT` L339 — `security/model/Permission.java`. **dao/entity/Permission.java** = JPA entity, not this enum. |

---

## Open questions for SED team

1. Confirm there is **no** `inArchive` (or equivalent) on `DocumentDto` JSON for `get_document`; is `status=ARCHIVE` the intended card signal?
2. Confirm Jackson serialization of `DocumentStatus` (enum name vs RU `getStatus()` label) and of `authorities` (`Permission` objects vs plain strings).
3. Confirm whether OpenSearch hit score should ever appear on full-search JSON items (today convert drops it).
4. Confirm Instant date format on wire (ISO-8601 assumed via JavaTimeModule).
