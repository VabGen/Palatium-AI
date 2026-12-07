# mcp_servers/edms/edms_adapter/directories/specs/org.py

"""Org structure directories (employees, departments, posts)."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

SPECS: tuple[DirectorySpec, ...] = (
    DirectorySpec(
        id=DirectoryId.EMPLOYEES,
        category=DirectoryCategory.ORG,
        title="Сотрудники (действующие)",
        path="/api/employee",
        when_to_use=(
            "Нужен список/поиск действующих сотрудников через общий каталог. Для ФИО в диалоге предпочитай search_employees."
        ),
        do_not_use_for="Не уволенные — employees_fired; не «кто я» — get_current_user; не документы.",
        returns="id + ФИО/post",
        cite="EmployeeController api/employee fired=false",
        default_query={"fired": False, "active": True},
        related_tools=("search_employees", "get_current_user", "search_directory"),
    ),
    DirectorySpec(
        id=DirectoryId.EMPLOYEES_FIRED,
        category=DirectoryCategory.ORG,
        title="Уволенные сотрудники",
        path="/api/employee",
        when_to_use="Нужен id/ФИО уволенного сотрудника (история, старые исполнители).",
        do_not_use_for="Не действующие — employees / search_employees; не оргструктура подразделений.",
        returns="id + ФИО (fired=true)",
        cite="EmployeeController api/employee fired=true",
        default_query={"fired": True},
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.DEPARTMENTS_ROOTS,
        category=DirectoryCategory.ORG,
        title="Подразделения (корни дерева)",
        path="/api/department/roots",
        when_to_use=(
            "Нужны корневые подразделения; дочерние — parent_id=hit.id; "
            "точное имя отдела — match_mode=fts; сотрудники — list_department_employees."
        ),
        do_not_use_for="Не сотрудники по ФИО — search_employees; не должности — post.",
        returns="id + name (+ children hints)",
        cite="DepartmentController api/department/roots (+ child-departments/{id}, /fts-name)",
        related_tools=("search_directory", "list_department_employees", "search_employees"),
        supports_fts_name=True,
    ),
    DirectorySpec(
        id=DirectoryId.POST,
        category=DirectoryCategory.ORG,
        title="Должности",
        path="/api/post",
        when_to_use="Нужен id должности (штатное расписание) для карточки сотрудника или фильтра.",
        do_not_use_for="Не ФИО сотрудника — search_employees; не роли доступа — role.",
        returns="id + name",
        cite="PostController api/post",
        related_tools=("search_directory",),
    ),
)
