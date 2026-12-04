# PAGE_REGISTRY — skeleton (page-context later)

**Source:** `JavaEdms/frontend/src/constants/content/route.js`  
**Актуально на:** 2026-12-02. Not wired to MCP tools in W0/W1.

| page_type | URL pattern | Entity id source | Candidate later tools |
|-----------|-------------|------------------|------------------------|
| `home` | `/home-page` | — | `get_current_user`, `daily_digest` (later) |
| `search_results` | `/search` | query/filters in view state | `search_documents`, `answer_about_page` (later) |
| `document_card` | `/document-form/{id}`; `/document-form/{id}/tab/{tab}` | path id | `get_document`, `archive_document` |
| `document_create` | `/document-form/profile-id/{profileId}` | profile id | create RKK (later) |
| `document_list` | `/document/{incoming\|outgoing\|intern\|…}/…` + status segments | filters | `search_documents` |
| `my_docs` | `/document/my-docs` | — | `search_documents` |
| `execution_list` | `/document/execution` | — | tasks (later) |
| `task_list` | `/task/execution`, `/task/…` | — | tasks (later) |
| `employee_directory` | `/employee-view`, `/employee-form` | — | `search_employees` |
| `directories` | `/document-type-view`, `/doc-profile-view`, … | — | `list_reference` (later) |

**Client context shape (future):** `page_type`, `entity.{type,id}`, `view_state`, `visible_data` — untrusted input.
