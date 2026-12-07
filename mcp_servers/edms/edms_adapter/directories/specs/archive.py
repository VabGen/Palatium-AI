# mcp_servers/edms/edms_adapter/directories/specs/archive.py

"""Archive-affair directories."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

SPECS: tuple[DirectorySpec, ...] = (
    DirectorySpec(
        id=DirectoryId.UNIFIED_DOCUMENTATION_SYSTEM,
        category=DirectoryCategory.ARCHIVE,
        title="Классы документов (ЕДС)",
        path="/api/unified-documentation-system",
        when_to_use="Нужен класс/код единой документации для архивного учёта.",
        do_not_use_for="Не поиск документов в архиве РКК — search_documents doc_in_archive=ARCHIVE.",
        returns="id + code + name",
        cite="UnifiedDocumentationSystemController",
        default_query={"sort": "name,ASC", "page": 0, "size": 30},
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.DOCUMENT_LANGUAGE,
        category=DirectoryCategory.ARCHIVE,
        title="Языки документов",
        path="/api/document-language",
        when_to_use="Нужен язык документа (languageCode) для карточки/архива.",
        do_not_use_for="Не локаль UI пользователя — get_current_user/settings.",
        returns="id + languageCode",
        cite="DocumentLanguageController api/document-language",
        default_query={"sort": "languageCode,ASC", "page": 0, "size": 30},
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.ARCHIVE_FUND,
        category=DirectoryCategory.ARCHIVE,
        title="Архивные фонды",
        path="/api/archive-fund",
        when_to_use="Нужен архивный фонд (код/название) для номенклатуры/стеллажей.",
        do_not_use_for="Не стеллажи — nomenclature_shelving_shelve.",
        returns="id + code + name",
        cite="ArchiveFundController api/archive-fund",
        default_query={"sort": "code,ASC", "page": 0, "size": 30},
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.NOMENCLATURE_SHELVING_SHELVE,
        category=DirectoryCategory.ARCHIVE,
        title="Стеллажи и полки",
        path="/api/nomenclature-shelving-shelve",
        when_to_use="Нужно место хранения (стеллаж/полка) с привязкой к фонду.",
        do_not_use_for="Не сам фонд — archive_fund.",
        returns="id + labels + fund",
        cite="NomenclatureShelvingShelveController",
        default_query={
            "includes": "ARCHIVE_FUND",
            "sort": "fund.code,fund.name,ASC",
            "page": 0,
            "size": 30,
        },
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.NOMENCLATURE_AFFAIR_PRINT_TEMPLATE,
        category=DirectoryCategory.ARCHIVE,
        title="Шаблоны печатных форм дел",
        path="/api/nomenclature-affair-print-template",
        when_to_use="Нужен шаблон печати номенклатурного дела.",
        do_not_use_for="Не общие печатные формы РКК — template.",
        returns="id + name",
        cite="NomenclatureAffairPrintTemplateController",
        default_query={"sort": "name,ASC", "page": 0, "size": 30},
        related_tools=("search_directory",),
    ),
)
