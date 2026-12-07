# mcp_servers/edms/edms_adapter/client/normalize.py

"""Normalize SED list/page payloads without inventing entity ids."""

from __future__ import annotations

from typing import Any

# Hard ceiling for SED page size (JavaEdms Pageable; keep LLM context small).
EDMS_PAGE_SIZE_MAX = 50
EDMS_PAGE_SIZE_DEFAULT = 5
EDMS_TITLE_MAX_CHARS_DEFAULT = 160

# Stub-only sentinels for deterministic empty/deny drills (never sent to live SED).
STUB_EMPTY_QUERY = "__empty__"
STUB_MISSING_DOCUMENT_ID = "__missing__"
STUB_FORBIDDEN_DOCUMENT_ID = "__forbidden__"


def clamp_page_size(size: int, *, default: int = EDMS_PAGE_SIZE_DEFAULT) -> int:
    """Clamp requested page size into ``[1, EDMS_PAGE_SIZE_MAX]``."""
    if size <= 0:
        return default
    return min(size, EDMS_PAGE_SIZE_MAX)


def extract_items(raw: Any) -> list[Any]:
    """Pull item list from Spring page / slice / bare list."""
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    for key in ("content", "items", "hits", "data"):
        value = raw.get(key)
        if isinstance(value, list):
            return value
    return []


def extract_total(raw: Any, *, returned: int) -> int:
    """Best-effort total from page metadata; never invent beyond returned."""
    if isinstance(raw, dict):
        for key in ("totalElements", "total", "totalHits"):
            value = raw.get(key)
            if isinstance(value, int) and value >= 0:
                return value
            if isinstance(value, str) and value.isdigit():
                return int(value)
    return returned


def truncate_text(value: object, *, max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT) -> str:
    """Truncate free text for progressive disclosure (never invent content)."""
    text = str(value or "").strip()
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)] + "…"


def normalize_document_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map SED search/list payload to ``{document_id, title, score}`` hits."""
    hits: list[dict[str, Any]] = []
    for item in extract_items(raw)[:limit]:
        if isinstance(item, str) and item.strip():
            hits.append({"document_id": item.strip(), "title": "", "score": None})
            continue
        if not isinstance(item, dict):
            continue
        doc_id = item.get("id") or item.get("documentId") or item.get("document_id")
        if doc_id is None:
            continue
        title = item.get("shortSummary") or item.get("title") or item.get("regNumber") or ""
        hit: dict[str, Any] = {
            "document_id": str(doc_id),
            "title": truncate_text(title, max_chars=title_max_chars),
            "score": item.get("score"),
        }
        reg_number = item.get("regNumber") or item.get("reg_number")
        if reg_number is not None and str(reg_number).strip():
            hit["reg_number"] = truncate_text(reg_number, max_chars=title_max_chars)
        category = (
            item.get("docCategoryConst") or item.get("docCategoryConstant") or item.get("category") or item.get("docCategory")
        )
        if isinstance(category, dict):
            category = category.get("name") or category.get("const") or category.get("id")
        if category is not None and str(category).strip():
            hit["category"] = truncate_text(category, max_chars=title_max_chars)
        status = item.get("status")
        if isinstance(status, dict):
            status = status.get("name") or status.get("code") or status.get("id")
        if status is not None and str(status).strip():
            hit["status"] = truncate_text(status, max_chars=title_max_chars)
        hits.append(hit)
    return hits


def normalize_task_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map task slice payload to ``{task_id, text, status, document_id?}``."""
    hits: list[dict[str, Any]] = []
    for item in extract_items(raw)[:limit]:
        if not isinstance(item, dict):
            continue
        task_id = item.get("id") or item.get("taskId") or item.get("task_id")
        if task_id is None:
            continue
        text = item.get("taskText") or item.get("text") or item.get("content") or ""
        hit: dict[str, Any] = {
            "task_id": str(task_id),
            "text": truncate_text(text, max_chars=title_max_chars),
        }
        status = item.get("taskStatus") or item.get("status")
        if status is not None and str(status).strip():
            hit["status"] = truncate_text(status, max_chars=title_max_chars)
        doc = item.get("document")
        doc_id = item.get("documentId") or item.get("document_id")
        if isinstance(doc, dict) and doc_id is None:
            doc_id = doc.get("id")
        if doc_id is not None:
            hit["document_id"] = str(doc_id)
        hits.append(hit)
    return hits


def normalize_attachment_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map attachment list payload to ``{attachment_id, name, size, …}``."""
    items = raw if isinstance(raw, list) else extract_items(raw)
    hits: list[dict[str, Any]] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        att_id = item.get("id") or item.get("attachmentId") or item.get("attachment_id")
        if att_id is None:
            continue
        name = (
            item.get("name")
            or item.get("originalName")
            or item.get("sourceOriginalName")
            or item.get("source_original_name")
            or ""
        )
        hit: dict[str, Any] = {
            "attachment_id": str(att_id),
            "name": truncate_text(name, max_chars=title_max_chars),
        }
        size = item.get("size")
        if isinstance(size, int):
            hit["size"] = size
        upload = item.get("uploadDate") or item.get("upload_date")
        if upload is not None and str(upload).strip():
            hit["upload_date"] = truncate_text(upload, max_chars=title_max_chars)
        att_type = item.get("type") or item.get("attachmentDocumentType")
        if att_type is not None and str(att_type).strip():
            hit["type"] = truncate_text(att_type, max_chars=title_max_chars)
        hits.append(hit)
    return hits


def normalize_employee_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map employee slice payload to ``{employee_id, display_name, department, post}``."""
    hits: list[dict[str, Any]] = []
    for item in extract_items(raw)[:limit]:
        if not isinstance(item, dict):
            continue
        emp_id = item.get("id") or item.get("employeeId") or item.get("employee_id")
        if emp_id is None:
            continue
        name_parts = [
            str(item.get("lastName") or ""),
            str(item.get("firstName") or ""),
            str(item.get("middleName") or ""),
        ]
        display = " ".join(part for part in name_parts if part).strip() or str(
            item.get("fullName") or item.get("displayName") or item.get("fullPostName") or ""
        )
        dept = item.get("department")
        dept_name = ""
        if isinstance(dept, dict):
            dept_name = str(dept.get("name") or dept.get("departmentName") or "")
        hit: dict[str, Any] = {
            "employee_id": str(emp_id),
            "display_name": truncate_text(display, max_chars=title_max_chars),
            "department": truncate_text(dept_name, max_chars=title_max_chars),
        }
        post = _named_ref(item.get("post"), title_max_chars=title_max_chars)
        if post is None and item.get("fullPostName"):
            post = {"name": truncate_text(item["fullPostName"], max_chars=title_max_chars)}
        if post is not None:
            hit["post"] = post
        hits.append(hit)
    return hits


def _named_ref(raw: Any, *, title_max_chars: int) -> dict[str, str] | None:
    """Compact ``{id, name}`` from a nested SED DTO (or None)."""
    if not isinstance(raw, dict):
        return None
    ref_id = raw.get("id")
    name = raw.get("name") or raw.get("title") or raw.get("shortName") or raw.get("code") or ""
    if ref_id is None and not str(name).strip():
        return None
    out: dict[str, str] = {}
    if ref_id is not None and str(ref_id).strip():
        out["id"] = str(ref_id)
    if str(name).strip():
        out["name"] = truncate_text(name, max_chars=title_max_chars)
    return out or None


def _user_info_ref(raw: Any, *, title_max_chars: int) -> dict[str, str] | None:
    """Compact author/executor ``UserInfoDto`` → id + display name."""
    if not isinstance(raw, dict):
        return None
    emp_id = raw.get("employeeId") or raw.get("employee_id")
    if emp_id is None and isinstance(raw.get("employee"), dict):
        emp_id = raw["employee"].get("id")
    parts = [
        str(raw.get("lastName") or ""),
        str(raw.get("firstName") or ""),
        str(raw.get("middleName") or ""),
    ]
    display = " ".join(part for part in parts if part).strip()
    if emp_id is None and not display:
        return None
    out: dict[str, str] = {}
    if emp_id is not None and str(emp_id).strip():
        out["employee_id"] = str(emp_id)
    if display:
        out["display_name"] = truncate_text(display, max_chars=title_max_chars)
    dept = raw.get("authorDepartmentName") or ""
    if not dept and isinstance(raw.get("authorDepartment"), dict):
        dept = raw["authorDepartment"].get("name") or ""
    if str(dept).strip():
        out["department"] = truncate_text(dept, max_chars=title_max_chars)
    return out or None


def summarize_attachments_brief(
    raw: Any,
    *,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
    limit: int = 20,
) -> dict[str, Any]:
    """Attachment ids/names only — never file bytes or process metadata."""
    items_raw = None
    if isinstance(raw, dict):
        items_raw = raw.get("attachmentDocument") or raw.get("attachments")
    elif isinstance(raw, list):
        items_raw = raw
    if not isinstance(items_raw, list):
        return {"count": 0, "items": [], "truncated": False}
    items: list[dict[str, str]] = []
    for item in items_raw[:limit]:
        if not isinstance(item, dict):
            continue
        att_id = item.get("id") or item.get("attachmentId") or item.get("attachment_id")
        if att_id is None:
            continue
        name = item.get("name") or item.get("sourceOriginalName") or item.get("originalName") or ""
        entry: dict[str, str] = {"attachment_id": str(att_id)}
        if str(name).strip():
            entry["name"] = truncate_text(name, max_chars=title_max_chars)
        items.append(entry)
    return {
        "count": len(items_raw),
        "items": items,
        "truncated": len(items_raw) > len(items),
    }


def _card_correspondent(raw: dict[str, Any], *, title_max_chars: int) -> dict[str, str] | None:
    corr = _named_ref(raw.get("correspondent"), title_max_chars=title_max_chars)
    if corr is None and raw.get("correspondentId") is not None:
        corr = {"id": str(raw["correspondentId"])}
        cname = raw.get("correspondentName")
        if cname is not None and str(cname).strip():
            corr["name"] = truncate_text(cname, max_chars=title_max_chars)
    return corr


def _card_recipients(raw: dict[str, Any], *, title_max_chars: int) -> list[dict[str, str]]:
    recipients_raw = raw.get("recipientList")
    if not isinstance(recipients_raw, list):
        return []
    recipients: list[dict[str, str]] = []
    for item in recipients_raw[:20]:
        if not isinstance(item, dict):
            continue
        nested = _named_ref(
            item.get("correspondent") or item.get("recipient"),
            title_max_chars=title_max_chars,
        )
        if nested is None:
            nested = _named_ref(item, title_max_chars=title_max_chars)
        if nested is not None:
            recipients.append(nested)
    return recipients


def _attach_nested_refs(card: dict[str, Any], raw: dict[str, Any], *, title_max_chars: int) -> None:
    """Mutate card with whitelisted nested id/name refs from DocumentDto."""
    doc_type = _named_ref(raw.get("documentType"), title_max_chars=title_max_chars)
    if doc_type is None and raw.get("documentTypeId") is not None:
        doc_type = {"id": str(raw["documentTypeId"])}
    if doc_type is not None:
        card["document_type"] = doc_type
    corr = _card_correspondent(raw, title_max_chars=title_max_chars)
    if corr is not None:
        card["correspondent"] = corr
    recipients = _card_recipients(raw, title_max_chars=title_max_chars)
    if recipients:
        card["recipients"] = recipients
    author = _user_info_ref(raw.get("author"), title_max_chars=title_max_chars)
    if author is not None:
        card["author"] = author
    for key, src in (
        ("currency", "currency"),
        ("access_grief", "accessGrief"),
        ("delivery_method", "deliveryMethod"),
        ("registration_journal", "registrationJournal"),
    ):
        ref = _named_ref(raw.get(src), title_max_chars=title_max_chars)
        if ref is not None:
            card[key] = ref


def summarize_document_card(
    raw: Any,
    *,
    document_id: str,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
    include_dates: bool = False,
) -> dict[str, Any]:
    """Whitelist DocumentDto fields — never dump process history / full summary (W7).

    Nested entities that SED already returns on get-by-id (documentType, correspondent,
    author, …) are reduced to id/name refs for LLM hydration after search.
    """
    if not isinstance(raw, dict):
        return {
            "document_id": document_id,
            "title": "",
            "status": None,
            "category": None,
            "reg_number": None,
        }
    title = raw.get("shortSummary") or raw.get("title") or raw.get("regNumber") or ""
    status = raw.get("status")
    if isinstance(status, dict):
        status = status.get("status") or status.get("name")
    category = raw.get("docCategoryConstant") or raw.get("docCategoryConst") or raw.get("category") or raw.get("documentCategory")
    if isinstance(category, dict):
        category = category.get("const") or category.get("name") or category.get("id")
    card: dict[str, Any] = {
        "document_id": str(raw.get("id") or raw.get("document_id") or document_id),
        "title": truncate_text(title, max_chars=title_max_chars),
        "status": str(status) if status is not None else None,
        "category": str(category) if category is not None else None,
        "reg_number": str(raw.get("regNumber") or raw.get("reg_number") or "") or None,
    }
    if include_dates:
        create_date = raw.get("createDate") or raw.get("create_date")
        reg_date = raw.get("regDate") or raw.get("dateReg") or raw.get("reg_date")
        if create_date is not None and str(create_date).strip():
            card["create_date"] = truncate_text(create_date, max_chars=title_max_chars)
        if reg_date is not None and str(reg_date).strip():
            card["reg_date"] = truncate_text(reg_date, max_chars=title_max_chars)
    _attach_nested_refs(card, raw, title_max_chars=title_max_chars)
    return {key: value for key, value in card.items() if value not in (None, "", [], {})}


def _permission_candidates(permission_raw: Any) -> list[Any]:
    if isinstance(permission_raw, list):
        return permission_raw
    if not isinstance(permission_raw, dict):
        return []
    for key in ("operations", "allowed", "permissions", "docOperations"):
        value = permission_raw.get(key)
        if isinstance(value, list):
            return value
    return [key for key, flag in permission_raw.items() if flag is True]


def _permission_op_name(item: Any) -> str | None:
    if isinstance(item, str) and item.strip():
        return item.strip()
    if isinstance(item, dict):
        name = item.get("name") or item.get("operation") or item.get("type") or item.get("id")
        if name is not None and str(name).strip():
            return str(name).strip()
    return None


def summarize_permission_ops(permission_raw: Any, *, limit: int = 40) -> list[str]:
    """Extract allowed DocOperationType names only — never dump full ACL container."""
    if permission_raw is None:
        return []
    ops: list[str] = []
    for item in _permission_candidates(permission_raw):
        if len(ops) >= limit:
            break
        name = _permission_op_name(item)
        if name is not None:
            ops.append(name)
    return ops


def _trimmed_field(raw: Any, *keys: str) -> str | None:
    for key in keys:
        value = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def merge_self_employee_profile(
    user: dict[str, Any],
    raw_employee: Any,
    *,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Overlay self ``EmployeeDto`` contact/org onto ``get_current_user`` card.

    Own phone/email are allowed here (Settings + «мой телефон»); ``get_employee``
    for *other* people still uses ``summarize_employee_card`` without contacts.
    """
    if not isinstance(raw_employee, dict):
        return user
    out = dict(user)
    mapping: tuple[tuple[str, str | None], ...] = (
        ("phone", _trimmed_field(raw_employee, "phone")),
        ("email", _trimmed_field(raw_employee, "email", "mail")),
        ("extension_number", _trimmed_field(raw_employee, "extensionNumber")),
        ("office_room", _trimmed_field(raw_employee, "officeRoom")),
    )
    for key, value in mapping:
        if value:
            out[key] = truncate_text(value, max_chars=title_max_chars)
    if not out.get("full_post_name"):
        full_post = _trimmed_field(raw_employee, "fullPostName")
        if full_post:
            out["full_post_name"] = truncate_text(full_post, max_chars=title_max_chars)
    dept_name = _trimmed_field(raw_employee.get("department"), "name", "departmentName")
    if dept_name:
        out["department"] = truncate_text(dept_name, max_chars=title_max_chars)
    post_name = _trimmed_field(raw_employee.get("post"), "name", "postName")
    if post_name:
        out["post"] = truncate_text(post_name, max_chars=title_max_chars)
    return out


#: EmployeeDto wire may carry contact PII — never copy these into *other*-employee cards.
_EMPLOYEE_CARD_PII_KEYS: frozenset[str] = frozenset(
    {
        "phone",
        "email",
        "mail",
        "personalPhone",
        "personal_phone",
        "mobile",
        "mobilePhone",
        "mobile_phone",
        "homePhone",
        "home_phone",
        "password",
        "passwordHash",
        "password_hash",
    }
)


def summarize_employee_card(
    raw: Any,
    *,
    employee_id: str,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Whitelist EmployeeDto — post/department refs only (no phone/email dump)."""
    if not isinstance(raw, dict):
        return {"employee_id": employee_id, "display_name": ""}
    emp_id = raw.get("id") or raw.get("employeeId") or employee_id
    parts = [
        str(raw.get("lastName") or ""),
        str(raw.get("firstName") or ""),
        str(raw.get("middleName") or ""),
    ]
    display = " ".join(part for part in parts if part).strip() or str(
        raw.get("fullName") or raw.get("displayName") or raw.get("fullPostName") or ""
    )
    card: dict[str, Any] = {
        "employee_id": str(emp_id),
        "display_name": truncate_text(display, max_chars=title_max_chars),
    }
    dept = _named_ref(raw.get("department"), title_max_chars=title_max_chars)
    if dept is not None:
        card["department"] = dept
    post = _named_ref(raw.get("post"), title_max_chars=title_max_chars)
    if post is not None:
        card["post"] = post
    if raw.get("fired") is True:
        card["fired"] = True
    if raw.get("active") is False:
        card["active"] = False
    return {key: value for key, value in card.items() if value not in (None, "", [], {}) and key not in _EMPLOYEE_CARD_PII_KEYS}


def _task_executor_refs(raw: dict[str, Any], *, title_max_chars: int) -> list[dict[str, str]]:
    executors_raw = raw.get("executors") or raw.get("executorList")
    if not isinstance(executors_raw, list):
        return []
    executors: list[dict[str, str]] = []
    for item in executors_raw[:20]:
        ref = _user_info_ref(item, title_max_chars=title_max_chars)
        if ref is None and isinstance(item, dict):
            ref = _named_ref(item.get("employee") or item, title_max_chars=title_max_chars)
            if ref is not None and "employee_id" not in ref and "id" in ref:
                ref = {"employee_id": ref["id"], **{k: v for k, v in ref.items() if k != "id"}}
                if "name" in ref:
                    ref["display_name"] = ref.pop("name")
        if ref is not None:
            executors.append(ref)
    return executors


def summarize_task_card(
    raw: Any,
    *,
    task_id: str,
    document_id: str,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Whitelist TaskDto — text/status/executors; no full process dump."""
    if not isinstance(raw, dict):
        return {"task_id": task_id, "document_id": document_id, "text": ""}
    tid = raw.get("id") or raw.get("taskId") or task_id
    text = raw.get("taskText") or raw.get("text") or raw.get("content") or ""
    status = raw.get("taskStatus") or raw.get("status")
    if isinstance(status, dict):
        status = status.get("name") or status.get("status") or status.get("code")
    doc = raw.get("document")
    doc_id = raw.get("documentId") or document_id
    if isinstance(doc, dict) and doc.get("id") is not None:
        doc_id = doc.get("id")
    card: dict[str, Any] = {
        "task_id": str(tid),
        "document_id": str(doc_id) if doc_id is not None else document_id,
        "text": truncate_text(text, max_chars=title_max_chars),
    }
    if status is not None and str(status).strip():
        card["status"] = truncate_text(status, max_chars=title_max_chars)
    author = _user_info_ref(raw.get("author") or raw.get("userInfo"), title_max_chars=title_max_chars)
    if author is not None:
        card["author"] = author
    executors = _task_executor_refs(raw, title_max_chars=title_max_chars)
    if executors:
        card["executors"] = executors
    control = raw.get("control")
    if isinstance(control, dict):
        ctype = _named_ref(control.get("controlType") or control, title_max_chars=title_max_chars)
        if ctype is not None:
            card["control_type"] = ctype
    return {key: value for key, value in card.items() if value not in (None, "", [], {})}


def summarize_directory_item(
    raw: Any,
    *,
    item_id: str,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Generic directory card: id + name (+ optional nested named refs)."""
    if not isinstance(raw, dict):
        return {"id": item_id, "name": ""}
    rid = raw.get("id") or item_id
    name = raw.get("name") or raw.get("journalName") or raw.get("title") or raw.get("shortName") or raw.get("code") or ""
    card: dict[str, Any] = {
        "id": str(rid),
        "name": truncate_text(name, max_chars=title_max_chars),
    }
    for key, src in (
        ("department", "department"),
        ("country", "country"),
        ("delivery_method", "deliveryMethod"),
        ("leader", "leader"),
        ("parent", "parentDepartment"),
        ("post", "post"),
    ):
        ref = _named_ref(raw.get(src), title_max_chars=title_max_chars)
        if ref is not None:
            card[key] = ref
    return {key: value for key, value in card.items() if value not in (None, "", [], {})}


def normalize_related_document_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map DocumentLinkDto list → related document ids for hydrate."""
    items = raw if isinstance(raw, list) else extract_items(raw)
    hits: list[dict[str, Any]] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        link_doc = item.get("docLink") or item.get("documentLink") or item.get("document")
        link_id = item.get("docLinkId") or item.get("documentLinkId")
        title = ""
        if isinstance(link_doc, dict):
            link_id = link_doc.get("id") or link_id
            title = link_doc.get("shortSummary") or link_doc.get("regNumber") or link_doc.get("title") or ""
        if link_id is None:
            continue
        hit: dict[str, Any] = {
            "document_id": str(link_id),
            "title": truncate_text(title, max_chars=title_max_chars),
        }
        link_type = item.get("type") or item.get("documentLinkType")
        if link_type is not None and str(link_type).strip():
            hit["link_type"] = truncate_text(link_type, max_chars=title_max_chars)
        hits.append(hit)
    return hits


def summarize_named_collection(
    raw: Any,
    *,
    limit: int = 40,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, str]]:
    """Whitelist role/group-like collections to id+name."""
    if isinstance(raw, list):
        items: list[Any] = raw
    elif isinstance(raw, set):
        items = list(raw)
    else:
        items = extract_items(raw)
    out: list[dict[str, str]] = []
    for item in items[:limit]:
        ref = _named_ref(item, title_max_chars=title_max_chars)
        if ref is not None:
            out.append(ref)
    return out


def _process_activity_entries(raw_items: Any, *, title_max_chars: int) -> list[dict[str, str]]:
    activities: list[dict[str, str]] = []
    if not isinstance(raw_items, list):
        return activities
    for item in raw_items[:40]:
        if not isinstance(item, dict):
            continue
        entry: dict[str, str] = {}
        aid = item.get("activityId") or item.get("id")
        atype = item.get("activityType") or item.get("type")
        if aid is not None and str(aid).strip():
            entry["activity_id"] = truncate_text(aid, max_chars=title_max_chars)
        if atype is not None and str(atype).strip():
            entry["activity_type"] = truncate_text(atype, max_chars=title_max_chars)
        if entry:
            activities.append(entry)
    return activities


def _process_incident_entries(raw_items: Any, *, title_max_chars: int) -> list[dict[str, str]]:
    incidents: list[dict[str, str]] = []
    if not isinstance(raw_items, list):
        return incidents
    for item in raw_items[:20]:
        if isinstance(item, dict):
            entry: dict[str, str] = {}
            iid = item.get("id") or item.get("incidentId") or item.get("activityId")
            msg = item.get("message") or item.get("activityId") or ""
            if iid is not None:
                entry["id"] = truncate_text(iid, max_chars=title_max_chars)
            if str(msg).strip():
                entry["message"] = truncate_text(msg, max_chars=title_max_chars)
            if entry:
                incidents.append(entry)
        elif item is not None:
            incidents.append({"id": truncate_text(item, max_chars=title_max_chars)})
    return incidents


def _process_history_entries(history: Any, *, title_max_chars: int) -> list[str]:
    if not isinstance(history, (list, set)):
        return []
    return [
        truncate_text(item, max_chars=title_max_chars) for item in list(history)[:40] if item is not None and str(item).strip()
    ]


def summarize_process_activity(
    raw: Any,
    *,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Whitelist BPMN activity summary — never dump xml / conditionCatalog."""
    if not isinstance(raw, dict):
        return {"activities": [], "incidents": [], "history": [], "has_xml": False}
    return {
        "activities": _process_activity_entries(raw.get("activities"), title_max_chars=title_max_chars),
        "incidents": _process_incident_entries(raw.get("incidents"), title_max_chars=title_max_chars),
        "history": _process_history_entries(raw.get("history"), title_max_chars=title_max_chars),
        "has_xml": bool(raw.get("xml")),
    }


def summarize_saved_filter(
    raw: Any,
    *,
    filter_id: str,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> dict[str, Any]:
    """Whitelist saved filter metadata + field keys (not full dump if huge)."""
    if not isinstance(raw, dict):
        return {"filter_id": filter_id, "name": "", "field_keys": [], "field_preview": {}}
    fid = raw.get("id") or filter_id
    name = raw.get("name") or raw.get("title") or ""
    field = raw.get("field")
    field_keys: list[str] = []
    field_preview: dict[str, Any] = {}
    if isinstance(field, dict):
        field_keys = [str(key) for key in list(field.keys())[:64]]
        for key in field_keys[:24]:
            value = field.get(key)
            if isinstance(value, (str, int, bool)) or value is None:
                field_preview[key] = truncate_text(value, max_chars=title_max_chars) if isinstance(value, str) else value
            elif isinstance(value, list) and len(value) <= 8:
                field_preview[key] = value
    color = truncate_text(raw.get("color") or "", max_chars=32)
    return {
        "filter_id": str(fid),
        "name": truncate_text(name, max_chars=title_max_chars),
        "color": color or None,
        "field_keys": field_keys,
        "field_preview": field_preview,
    }


def summarize_queue_count(raw: Any) -> dict[str, int | None]:
    """Normalize DocumentCounterLong / TaskCounterLong / TaskCounter / int."""
    if isinstance(raw, int):
        return {"count": raw}
    if not isinstance(raw, dict):
        return {"count": None}
    if isinstance(raw.get("count"), int):
        return {"count": raw["count"]}
    # Aggregate TaskCounter / DocumentCounter — expose known long fields only.
    out: dict[str, int | None] = {"count": None}
    mapped = {
        "on_execution": "onExecution",
        "expires": "expires",
        "overdue": "overdue",
        "on_control": "onControl",
        "in_work": "docCountInWork",
        "introduction": "docCountIntroduction",
        "additional_agreement": "docCountAdditionalAgreement",
        "control": "docCountControl",
    }
    for out_key, src in mapped.items():
        value = raw.get(src)
        if isinstance(value, int):
            out[out_key] = value
    if len(out) == 1:
        # Single unknown shape — still fail-closed without inventing totals.
        return {"count": None}
    return out


def normalize_recipient_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Whitelist DocumentRecipientDto list."""
    hits: list[dict[str, Any]] = []
    items = raw if isinstance(raw, list) else extract_items(raw)
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        rid = item.get("id")
        if rid is None:
            continue
        hit: dict[str, Any] = {
            "recipient_id": str(rid),
            "name": truncate_text(item.get("name") or item.get("toPeople") or "", max_chars=title_max_chars),
        }
        status = item.get("status")
        if status is not None and str(status).strip():
            hit["status"] = truncate_text(status, max_chars=title_max_chars)
        corr = _named_ref(item.get("correspondent"), title_max_chars=title_max_chars)
        if corr is None and item.get("correspondentId") is not None:
            corr = {"id": str(item["correspondentId"])}
        if corr is not None:
            hit["correspondent"] = corr
        hits.append(hit)
    return hits


def normalize_introduction_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Whitelist IntroductionDto list."""
    hits: list[dict[str, Any]] = []
    items = raw if isinstance(raw, list) else extract_items(raw)
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        iid = item.get("id")
        if iid is None:
            continue
        hit: dict[str, Any] = {"introduction_id": str(iid)}
        author = _user_info_ref(item.get("author"), title_max_chars=title_max_chars)
        if author is not None:
            hit["author"] = author
        stamp = _user_info_ref(item.get("introductionStamp"), title_max_chars=title_max_chars)
        if stamp is not None:
            hit["stamp"] = stamp
        comment = item.get("comment")
        if comment is not None and str(comment).strip():
            hit["comment"] = truncate_text(comment, max_chars=title_max_chars)
        if item.get("introductionDate") is not None:
            hit["introduction_date"] = truncate_text(item["introductionDate"], max_chars=title_max_chars)
        hits.append(hit)
    return hits


def normalize_additional_document_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Whitelist AdditionalDocumentDto list."""
    hits: list[dict[str, Any]] = []
    items = raw if isinstance(raw, list) else extract_items(raw)
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        aid = item.get("id")
        if aid is None:
            continue
        hit: dict[str, Any] = {
            "additional_document_id": str(aid),
            "doc_number": truncate_text(item.get("docNumber") or "", max_chars=title_max_chars),
        }
        dtype = _named_ref(item.get("additionalDocumentType"), title_max_chars=title_max_chars)
        if dtype is None and item.get("additionalDocumentTypeId") is not None:
            dtype = {"id": str(item["additionalDocumentTypeId"])}
        if dtype is not None:
            hit["type"] = dtype
        note = item.get("note")
        if note is not None and str(note).strip():
            hit["note"] = truncate_text(note, max_chars=title_max_chars)
        hits.append(hit)
    return hits


def normalize_comment_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Whitelist SimpleDocumentCommentDto list."""
    hits: list[dict[str, Any]] = []
    items = raw if isinstance(raw, list) else extract_items(raw)
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        if cid is None:
            continue
        parts = [
            str(item.get("lastName") or ""),
            str(item.get("firstName") or ""),
            str(item.get("middleName") or ""),
        ]
        display = " ".join(part for part in parts if part).strip()
        hit: dict[str, Any] = {
            "comment_id": str(cid),
            "text": truncate_text(item.get("text") or "", max_chars=title_max_chars),
        }
        if item.get("employeeId") is not None:
            hit["employee_id"] = str(item["employeeId"])
        if display:
            hit["display_name"] = truncate_text(display, max_chars=title_max_chars)
        status = item.get("commentStatus") or item.get("status")
        if status is not None and str(status).strip():
            hit["status"] = truncate_text(status, max_chars=title_max_chars)
        hits.append(hit)
    return hits


def normalize_employee_list_hits(
    raw: Any,
    *,
    limit: int,
    title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT,
) -> list[dict[str, Any]]:
    """Map department employee list → hydrate via get_employee."""
    hits: list[dict[str, Any]] = []
    items = raw if isinstance(raw, list) else extract_items(raw)
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        emp_id = item.get("id") or item.get("employeeId")
        if emp_id is None:
            continue
        parts = [
            str(item.get("lastName") or ""),
            str(item.get("firstName") or ""),
            str(item.get("middleName") or ""),
        ]
        display = " ".join(part for part in parts if part).strip() or str(item.get("fullName") or item.get("displayName") or "")
        hit: dict[str, Any] = {
            "employee_id": str(emp_id),
            "display_name": truncate_text(display, max_chars=title_max_chars),
        }
        post = _named_ref(item.get("post"), title_max_chars=title_max_chars)
        if post is None and item.get("fullPostName"):
            post = {"name": truncate_text(item["fullPostName"], max_chars=title_max_chars)}
        if post is not None:
            hit["post"] = post
        hits.append(hit)
    return hits


def _me_display_name(raw: dict[str, Any]) -> str:
    parts = [
        str(raw.get("lastName") or ""),
        str(raw.get("firstName") or ""),
        str(raw.get("middleName") or ""),
    ]
    joined = " ".join(part for part in parts if part).strip()
    if joined:
        return joined
    return str(raw.get("fullName") or raw.get("displayName") or "").strip()


def _me_role_ids_and_names(roles_raw: Any) -> tuple[list[str], list[str]]:
    """Split ``/me`` roles into UUID ids and optional embedded names (B7)."""
    role_ids: list[str] = []
    roles_named: list[str] = []
    if not isinstance(roles_raw, (list, set)):
        return role_ids, roles_named
    for item in list(roles_raw)[:32]:
        if isinstance(item, str) and item.strip():
            role_ids.append(item.strip())
            continue
        if not isinstance(item, dict):
            continue
        rid = item.get("id") or item.get("roleId")
        if rid is not None and str(rid).strip():
            role_ids.append(str(rid).strip())
        name = item.get("name") or item.get("systemName") or item.get("role")
        if isinstance(name, str) and name.strip():
            roles_named.append(name.strip())
    return role_ids, roles_named


def _me_authority_names(auth_raw: Any) -> list[str]:
    authorities: list[str] = []
    if not isinstance(auth_raw, (list, set)):
        return authorities
    for item in list(auth_raw)[:64]:
        if isinstance(item, str) and item.strip():
            authorities.append(item.strip())
        elif isinstance(item, dict):
            name = item.get("authority") or item.get("name")
            if isinstance(name, str) and name.strip():
                authorities.append(name.strip())
    return authorities


def _me_department_name(raw: dict[str, Any]) -> str:
    dept_name = str(raw.get("departmentName") or raw.get("department_name") or "").strip()
    if dept_name:
        return dept_name
    dept = raw.get("department")
    if isinstance(dept, dict):
        return str(dept.get("name") or dept.get("departmentName") or "").strip()
    if isinstance(dept, str):
        return dept.strip()
    return ""


def summarize_current_user(raw: Any, *, title_max_chars: int = EDMS_TITLE_MAX_CHARS_DEFAULT) -> dict[str, Any]:
    """Whitelist CurrentUser fields for the assistant (no full employee dump).

    SoT: ``CurrentUser`` wire (``departmentName`` / ``fullPostName`` flat strings;
    ``roles`` = role UUIDs; ``authorities`` = Permission names). Phone/password
    and other PII keys are dropped.
    """
    empty: dict[str, Any] = {
        "employee_id": None,
        "display_name": "",
        "full_post_name": "",
        "department": "",
        "role_ids": [],
        "roles": [],
        "authorities": [],
    }
    if not isinstance(raw, dict):
        return empty
    emp_id = raw.get("id") or raw.get("employeeId") or raw.get("employee_id")
    role_ids, roles_named = _me_role_ids_and_names(raw.get("roles"))
    return {
        "employee_id": str(emp_id) if emp_id is not None else None,
        "display_name": truncate_text(_me_display_name(raw), max_chars=title_max_chars),
        "full_post_name": truncate_text(
            str(raw.get("fullPostName") or raw.get("full_post_name") or "").strip(),
            max_chars=title_max_chars,
        ),
        "department": truncate_text(_me_department_name(raw), max_chars=title_max_chars),
        "role_ids": role_ids,
        # Named roles from embedded me payload, else UUID placeholders until …/role.
        "roles": roles_named or list(role_ids),
        "authorities": _me_authority_names(raw.get("authorities")),
    }
