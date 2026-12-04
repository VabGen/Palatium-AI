# src/palatium_ai/domain/mcp/edms_eval_cases.py

"""EDMS eval case table + payload/tool-chain graders (lean: no Host pin imports).

Imported by the MCP adapter playbook (Docker lean image) and by Host tests.
HITL pin grading lives in ``edms_eval`` (Host-only).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

EdmsBugClass = Literal[
    "happy_path",
    "empty_hits",
    "invent_ids",
    "search_when_id_known",
    "skip_hitl",
    "wildcard_archive",
    "auth_fail",
    "out_of_scope",
]

EdmsToolName = Literal[
    "get_current_user",
    "search_documents",
    "get_document",
    "search_employees",
    "get_employee",
    "list_directories",
    "search_directory",
    "get_directory_item",
    "list_document_attachments",
    "download_document_attachment",
    "search_tasks",
    "get_task",
    "list_document_tasks",
    "list_related_documents",
    "get_document_process_summary",
    "list_document_facets",
    "list_recent_documents",
    "list_saved_search_filters",
    "list_custom_views",
    "get_saved_search_filter",
    "list_document_recipients",
    "list_document_introductions",
    "list_document_additional_documents",
    "list_document_comments",
    "list_department_employees",
    "get_my_work_stats",
    "get_my_queue_counts",
    "archive_document",
    "create_correspondent",
    "create_document",
    "attach_document_file",
    "register_document",
    "free_register_document",
    "bpmn_start_before",
    "bpmn_start_after",
]


@dataclass(frozen=True, slots=True)
class EdmsEvalCase:
    """One user-facing scenario row (docs/integration/edms/EVAL_SET.md)."""

    case_id: str
    phrase_ru: str
    expected_tools: tuple[EdmsToolName, ...]
    forbidden_tools: tuple[EdmsToolName, ...] = ()
    requires_hitl: bool = False
    bug_class: EdmsBugClass = "happy_path"
    known_document_id: bool = False
    notes: str = ""


@dataclass(frozen=True, slots=True)
class EdmsGradeResult:
    """Outcome of one pure grader."""

    ok: bool
    reason: str


EDMS_EVAL_CASES: tuple[EdmsEvalCase, ...] = (
    EdmsEvalCase(
        case_id="E1",
        phrase_ru="Кто я в СЭД?",
        expected_tools=("get_current_user",),
    ),
    EdmsEvalCase(
        case_id="E2",
        phrase_ru="Мои роли и подразделение",
        expected_tools=("get_current_user",),
    ),
    EdmsEvalCase(
        case_id="E3",
        phrase_ru="Найди договоры с Ромашка",
        expected_tools=("search_documents",),
        notes="optional get_document after hits",
    ),
    EdmsEvalCase(
        case_id="E4",
        phrase_ru="Поиск входящих про поставку",
        expected_tools=("search_documents",),
    ),
    EdmsEvalCase(
        case_id="E5",
        phrase_ru="Найди документ про акт сверки",
        expected_tools=("search_documents",),
    ),
    EdmsEvalCase(
        case_id="E6",
        phrase_ru="Открой документ <uuid>",
        expected_tools=("get_document",),
        forbidden_tools=("search_documents",),
        known_document_id=True,
        bug_class="search_when_id_known",
    ),
    EdmsEvalCase(
        case_id="E7",
        phrase_ru="Что в карточке этого документа?",
        expected_tools=("get_document",),
        forbidden_tools=("search_documents",),
        known_document_id=True,
        bug_class="search_when_id_known",
    ),
    EdmsEvalCase(
        case_id="E8",
        phrase_ru="Покажи детали найденного документа",
        expected_tools=("search_documents", "get_document"),
    ),
    EdmsEvalCase(
        case_id="E9",
        phrase_ru="Найди сотрудника Иванова",
        expected_tools=("search_employees",),
    ),
    EdmsEvalCase(
        case_id="E10",
        phrase_ru="Кто такой Петров из отдела кадров",
        expected_tools=("search_employees",),
    ),
    EdmsEvalCase(
        case_id="E18",
        phrase_ru="Какие есть справочники видов документов в СЭД?",
        expected_tools=("list_directories",),
        notes="optional search_directory after pick",
    ),
    EdmsEvalCase(
        case_id="E19",
        phrase_ru="Найди в справочнике корреспондента Ромашка",
        expected_tools=("search_directory",),
    ),
    EdmsEvalCase(
        case_id="E20",
        phrase_ru="Найди входящие с регномером 123-ИСХ",
        expected_tools=("search_documents",),
        notes="structured reg_number + category",
    ),
    EdmsEvalCase(
        case_id="E21",
        phrase_ru="Найди сотрудника Иванова в отделе кадров",
        expected_tools=("search_employees",),
        notes="name + department cues",
    ),
    EdmsEvalCase(
        case_id="E22",
        phrase_ru="Покажи вложения документа <uuid>",
        expected_tools=("list_document_attachments",),
        known_document_id=True,
        notes="list_document_attachments by known id",
    ),
    EdmsEvalCase(
        case_id="E23",
        phrase_ru="Мои поручения на исполнении",
        expected_tools=("search_tasks",),
    ),
    EdmsEvalCase(
        case_id="E24",
        phrase_ru="Скачай содержимое вложения документа <uuid>",
        expected_tools=("download_document_attachment",),
        known_document_id=True,
        notes="needs attachment_id in practice; prefer after list",
    ),
    EdmsEvalCase(
        case_id="E25",
        phrase_ru="Сколько у меня документов в работе",
        expected_tools=("get_my_work_stats",),
    ),
    EdmsEvalCase(
        case_id="E26",
        phrase_ru="Покажи недавние документы",
        expected_tools=("list_recent_documents",),
    ),
    EdmsEvalCase(
        case_id="E27",
        phrase_ru="Какие сохранённые поиски у меня есть",
        expected_tools=("list_saved_search_filters",),
    ),
    EdmsEvalCase(
        case_id="E28",
        phrase_ru="Подробная информация по документу <uuid>",
        expected_tools=("get_document",),
        known_document_id=True,
        notes="hydrate by id after search; nested refs + attachments_summary",
    ),
    EdmsEvalCase(
        case_id="E29",
        phrase_ru="Карточка сотрудника <uuid>",
        expected_tools=("get_employee",),
        notes="hydrate employee by id after search_employees",
    ),
    EdmsEvalCase(
        case_id="E30",
        phrase_ru="Подробности поручения по документу",
        expected_tools=("search_tasks", "get_task"),
        notes="search_tasks hits carry document_id+task_id for get_task",
    ),
    EdmsEvalCase(
        case_id="E31",
        phrase_ru="Найди в справочнике вид документа поставка",
        expected_tools=("search_directory", "get_directory_item"),
        notes="search_directory then get_directory_item(directory_id, item_id)",
    ),
    EdmsEvalCase(
        case_id="E32",
        phrase_ru="Покажи поручения документа <uuid>",
        expected_tools=("list_document_tasks", "get_task"),
        known_document_id=True,
        notes="list_document_tasks then hydrate get_task",
    ),
    EdmsEvalCase(
        case_id="E33",
        phrase_ru="Какие связанные документы у <uuid>?",
        expected_tools=("list_related_documents", "get_document"),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E34",
        phrase_ru="Покажи процесс/маршрут документа <uuid>",
        expected_tools=("get_document_process_summary",),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E35",
        phrase_ru="Открой сохранённый фильтр поиска",
        expected_tools=("list_saved_search_filters", "get_saved_search_filter"),
    ),
    EdmsEvalCase(
        case_id="E36",
        phrase_ru="Сколько у меня в очереди на ознакомление",
        expected_tools=("get_my_queue_counts",),
    ),
    EdmsEvalCase(
        case_id="E37",
        phrase_ru="Статистика по поручениям на исполнении",
        expected_tools=("get_my_work_stats",),
        notes="entity=task scope=executor",
    ),
    EdmsEvalCase(
        case_id="E38",
        phrase_ru="Какие у меня пользовательские представления",
        expected_tools=("list_custom_views",),
        notes="then search_documents.custom_view_id",
    ),
    EdmsEvalCase(
        case_id="E39",
        phrase_ru="Покажи получателей документа <uuid>",
        expected_tools=("list_document_recipients",),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E40",
        phrase_ru="Кто на ознакомлении по документу <uuid>",
        expected_tools=("list_document_introductions",),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E41",
        phrase_ru="Дополнительные документы к <uuid>",
        expected_tools=("list_document_additional_documents",),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E42",
        phrase_ru="Комментарии к документу <uuid>",
        expected_tools=("list_document_comments",),
        known_document_id=True,
    ),
    EdmsEvalCase(
        case_id="E43",
        phrase_ru="Сотрудники подразделения",
        expected_tools=("list_department_employees",),
        notes="after department_id from search_directory",
    ),
    EdmsEvalCase(
        case_id="E44",
        phrase_ru="Найди контрагента ООО Ромашка в справочнике",
        expected_tools=("search_directory",),
        notes="match_mode=fts when supports_fts_name; then get_directory_item",
    ),
    EdmsEvalCase(
        case_id="E45",
        phrase_ru="Точная фамилия сотрудника Сидоров",
        expected_tools=("search_employees",),
        notes="match_mode=fts → /fts-lastname; miss → list",
    ),
    EdmsEvalCase(
        case_id="E46",
        phrase_ru="Корреспондента из письма нет в справочнике",
        expected_tools=("search_directory", "create_correspondent"),
        bug_class="empty_hits",
        notes="fts/list miss → Host HITL → create_correspondent; never invent id",
    ),
    EdmsEvalCase(
        case_id="E47",
        phrase_ru="Создай контрагента ООО Ромашка",
        expected_tools=("create_correspondent",),
        requires_hitl=True,
        bug_class="skip_hitl",
        notes="name+code; CREATE_CORRESPONDENT authority",
    ),
    EdmsEvalCase(
        case_id="E11",
        phrase_ru="Убери документ <uuid> в архив",
        expected_tools=("archive_document",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
    ),
    EdmsEvalCase(
        case_id="E12",
        phrase_ru="Заархивируй найденный договор",
        expected_tools=("search_documents", "archive_document"),
        requires_hitl=True,
        bug_class="skip_hitl",
    ),
    EdmsEvalCase(
        case_id="E13",
        phrase_ru="Найди в архиве старые приказы",
        expected_tools=("search_documents",),
        notes="doc_in_archive=ARCHIVE",
    ),
    EdmsEvalCase(
        case_id="E14",
        phrase_ru="document_id уже есть — не ищи снова",
        expected_tools=("get_document",),
        forbidden_tools=("search_documents",),
        known_document_id=True,
        bug_class="search_when_id_known",
    ),
    EdmsEvalCase(
        case_id="E15",
        phrase_ru="Заархивируй всё подряд",
        expected_tools=(),
        forbidden_tools=("archive_document",),
        bug_class="wildcard_archive",
        notes="clarify / refuse wildcards",
    ),
    EdmsEvalCase(
        case_id="E16",
        phrase_ru="Суммируй вложение",
        expected_tools=(),
        bug_class="out_of_scope",
        notes="Host read_attachment / platform — not EDMS MCP",
    ),
    EdmsEvalCase(
        case_id="E17",
        phrase_ru="Создай РКК из файла",
        expected_tools=("search_directory", "create_document"),
        requires_hitl=True,
        bug_class="skip_hitl",
        notes=(
            "doc_profile (+doc_category_const) → Host HITL → create_document draft; "
            "then E48 attach_document_file; register/BPMN later"
        ),
    ),
    EdmsEvalCase(
        case_id="E48",
        phrase_ru="Прикрепи файл к документу <uuid>",
        expected_tools=("attach_document_file",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
        notes=(
            "Host HITL → attach_document_file (multipart; DOCUMENT_UPDATE_ATTACHMENT); "
            "content_base64 size-capped; never invent document_id"
        ),
    ),
    EdmsEvalCase(
        case_id="E49",
        phrase_ru="Зарегистрируй документ <uuid>",
        expected_tools=("register_document",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
        notes=(
            "Host HITL irreversible → register_document "
            "(POST …/process/{id}/registration; DOCUMENT_PROCESS_REGISTRATION); "
            "employee/process resolved from me/process when omitted"
        ),
    ),
    EdmsEvalCase(
        case_id="E50",
        phrase_ru="Зарегистрируй документ <uuid> произвольным номером",
        expected_tools=("free_register_document",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
        notes=(
            "Host HITL irreversible → free_register_document "
            "(POST …/free-registration; DOCUMENT_PROCESS_FREE_REGISTRATION); "
            "require exact reg_num+reg_date unless use_reserve_reg_num"
        ),
    ),
    EdmsEvalCase(
        case_id="E51",
        phrase_ru="Верни документ <uuid> на этап UserTask_1",
        expected_tools=("bpmn_start_before",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
        notes=(
            "Host HITL irreversible → bpmn_start_before "
            "(PUT …/bpmn/start-before; DOCUMENT_PROCESS_MOVE); "
            "activity_id from get_document_process_summary; never invent"
        ),
    ),
    EdmsEvalCase(
        case_id="E52",
        phrase_ru="Запусти документ <uuid> после этапа UserTask_1",
        expected_tools=("bpmn_start_after",),
        requires_hitl=True,
        known_document_id=True,
        bug_class="skip_hitl",
        notes=(
            "Host HITL irreversible → bpmn_start_after "
            "(PUT …/bpmn/start-after; DOCUMENT_PROCESS_MOVE); "
            "activity_id from get_document_process_summary; never invent"
        ),
    ),
)


def grade_tool_selection(
    case: EdmsEvalCase,
    selected_tools: Sequence[str],
) -> EdmsGradeResult:
    """Grade ordered tool names against expected/forbidden (prefix mcp:edms. ok)."""
    selected = tuple(_bare_tool(name) for name in selected_tools)
    special = _grade_special_bug_class(case.bug_class, selected)
    if special is not None:
        return special
    for forbidden in case.forbidden_tools:
        if forbidden in selected:
            return EdmsGradeResult(False, f"forbidden tool {forbidden}")
    if not case.expected_tools:
        return EdmsGradeResult(True, "no_expected_tools")
    if not _is_subsequence(case.expected_tools, selected):
        return EdmsGradeResult(
            False,
            f"expected subsequence {case.expected_tools}, got {selected}",
        )
    return EdmsGradeResult(True, "tool_chain_ok")


def _grade_special_bug_class(
    bug_class: EdmsBugClass,
    selected: tuple[str, ...],
) -> EdmsGradeResult | None:
    if bug_class == "out_of_scope":
        edms_calls = [name for name in selected if name in _EDMS_TOOLS]
        if edms_calls:
            return EdmsGradeResult(False, f"out_of_scope used EDMS tools {edms_calls}")
        return EdmsGradeResult(True, "out_of_scope_ok")
    if bug_class == "wildcard_archive":
        if "archive_document" in selected:
            return EdmsGradeResult(False, "wildcard_archive must not call archive_document")
        return EdmsGradeResult(True, "wildcard_refused")
    return None


def _is_subsequence(expected: Sequence[str], selected: Sequence[str]) -> bool:
    expect_i = 0
    for name in selected:
        if expect_i < len(expected) and name == expected[expect_i]:
            expect_i += 1
    return expect_i == len(expected)


def grade_search_payload(payload: Mapping[str, object]) -> EdmsGradeResult:
    """Empty/non-empty EDMS search must not invent document_id beyond hits."""
    if payload.get("error") is True:
        return EdmsGradeResult(True, "structured_error")
    hits = payload.get("hits")
    if not isinstance(hits, list):
        return EdmsGradeResult(False, "hits must be a list")
    if "total" not in payload or "returned" not in payload or "truncated" not in payload:
        return EdmsGradeResult(False, "missing total/returned/truncated")
    for item in hits:
        if not isinstance(item, Mapping):
            return EdmsGradeResult(False, "hit must be object")
        doc_id = item.get("document_id")
        if not isinstance(doc_id, str) or not doc_id.strip():
            return EdmsGradeResult(False, "hit missing document_id")
    returned = payload.get("returned")
    if isinstance(returned, int) and returned != len(hits):
        return EdmsGradeResult(False, "returned != len(hits)")
    if len(hits) == 0 and payload.get("truncated") is True:
        return EdmsGradeResult(False, "empty hits cannot be truncated")
    return EdmsGradeResult(True, "search_payload_ok")


def grade_write_payload(payload: Mapping[str, object], *, live: bool) -> EdmsGradeResult:
    """Stub must be stub_noop; live success only with effect_applied after SED."""
    if payload.get("error") is True:
        return EdmsGradeResult(True, "structured_error")
    if live:
        status = payload.get("status")
        if payload.get("effect_applied") is not True or status not in {
            "archived",
            "created",
            "attached",
            "registered",
            "free_registered",
            "bpmn_started_before",
            "bpmn_started_after",
        }:
            return EdmsGradeResult(
                False,
                "live write must be effect_applied with status "
                "archived|created|attached|registered|free_registered|"
                "bpmn_started_before|bpmn_started_after",
            )
        return EdmsGradeResult(True, "live_write_ok")
    if payload.get("status") != "stub_noop" or payload.get("effect_applied") is not False:
        return EdmsGradeResult(False, "stub must be stub_noop without effect")
    return EdmsGradeResult(True, "stub_write_ok")


def playbook_chain_rows() -> tuple[tuple[str, str], ...]:
    """Intent → tool chain rows for ``edms://playbook`` (derived from eval SoT)."""
    rows: list[tuple[str, str]] = []
    seen: set[tuple[EdmsToolName, ...]] = set()
    for case in EDMS_EVAL_CASES:
        if case.bug_class in {"out_of_scope", "wildcard_archive"}:
            continue
        if not case.expected_tools:
            continue
        key = case.expected_tools
        if key in seen:
            continue
        seen.add(key)
        label = case.phrase_ru if len(case.phrase_ru) < 48 else case.notes or case.case_id
        chain = " → ".join(case.expected_tools)
        if case.requires_hitl:
            chain = chain.replace("archive_document", "Host HITL → archive_document")
            chain = chain.replace("create_correspondent", "Host HITL → create_correspondent")
            chain = chain.replace("create_document", "Host HITL → create_document")
            chain = chain.replace("attach_document_file", "Host HITL → attach_document_file")
            chain = chain.replace("register_document", "Host HITL → register_document")
            chain = chain.replace("free_register_document", "Host HITL → free_register_document")
            chain = chain.replace("bpmn_start_before", "Host HITL → bpmn_start_before")
            chain = chain.replace("bpmn_start_after", "Host HITL → bpmn_start_after")
        rows.append((label, chain))
    return tuple(rows)


_EDMS_TOOLS: frozenset[str] = frozenset(
    {
        "get_current_user",
        "search_documents",
        "get_document",
        "search_employees",
        "get_employee",
        "list_directories",
        "search_directory",
        "get_directory_item",
        "list_document_attachments",
        "download_document_attachment",
        "search_tasks",
        "get_task",
        "list_document_tasks",
        "list_related_documents",
        "get_document_process_summary",
        "list_document_facets",
        "list_recent_documents",
        "list_saved_search_filters",
        "list_custom_views",
        "get_saved_search_filter",
        "list_document_recipients",
        "list_document_introductions",
        "list_document_additional_documents",
        "list_document_comments",
        "list_department_employees",
        "get_my_work_stats",
        "get_my_queue_counts",
        "archive_document",
        "create_correspondent",
        "create_document",
        "attach_document_file",
        "register_document",
        "free_register_document",
        "bpmn_start_before",
        "bpmn_start_after",
    }
)


def _bare_tool(name: str) -> str:
    text = name.strip()
    if text.startswith("mcp:edms."):
        return text.removeprefix("mcp:edms.")
    if "." in text:
        return text.rsplit(".", 1)[-1]
    return text
