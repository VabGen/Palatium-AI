# mcp_servers/edms/edms_adapter/directories/types.py

"""Directory catalog types (SED reference books for MCP)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class DirectoryCategory(StrEnum):
    """User-facing directory groups (routing for list_directories)."""

    INFORMATIONAL = "informational"
    ORG = "org"
    APPEALS = "appeals"
    CONTRACTS = "contracts"
    AISMV = "aismv"
    ARCHIVE = "archive"
    SETUP = "setup"


class DirectoryId(StrEnum):
    """Stable catalog ids passed to ``search_directory``."""

    CONTROL_TYPE = "control_type"
    STORAGE_PERIOD = "storage_period"
    DOCUMENT_TYPE = "document_type"
    DELIVERY_METHOD = "delivery_method"
    CORRESPONDENT = "correspondent"
    CORRESPONDENT_GROUP = "correspondent_group"
    EMPLOYEES = "employees"
    EMPLOYEES_FIRED = "employees_fired"
    DEPARTMENTS_ROOTS = "departments_roots"
    POST = "post"
    CITIZEN_TYPE = "citizen_type"
    SOLUTION_RESULT = "solution_result"
    SUBJECT_PARENTS = "subject_parents"
    REGION = "region"
    DISTRICT = "district"
    CITY = "city"
    CITY_DISTRICT = "city_district"
    STREET = "street"
    COUNTRY = "country"
    CURRENCY = "currency"
    ADDITIONAL_DOCUMENT_TYPE = "additional_document_type"
    TYPICAL_CONTROL_POINT = "typical_control_point"
    TEMPLATE_CONTRACT = "template_contract"
    OAIS_SMDO_SUBSCRIBER = "oais_smdo_subscriber"
    OAIS_SMDO_SED_TYPE = "oais_smdo_sed_type"
    OAIS_SMDO_FILE_TYPE = "oais_smdo_file_type"
    OAIS_SMDO_DOC_TYPE = "oais_smdo_doc_type"
    AISMV_ORG_PACKAGE = "aismv_org_package"
    UNIFIED_DOCUMENTATION_SYSTEM = "unified_documentation_system"
    DOCUMENT_LANGUAGE = "document_language"
    ARCHIVE_FUND = "archive_fund"
    NOMENCLATURE_SHELVING_SHELVE = "nomenclature_shelving_shelve"
    NOMENCLATURE_AFFAIR_PRINT_TEMPLATE = "nomenclature_affair_print_template"
    ROLE = "role"
    GROUP = "group"
    PERSONAL_GROUP = "personal_group"
    ACCESS_GRIEF = "access_grief"
    CALENDAR = "calendar"
    BPMN = "bpmn"
    REG_JOURNAL = "reg_journal"
    TEMPLATE = "template"
    DOC_PROFILE = "doc_profile"
    DOCUMENT_FORM = "document_form"


@dataclass(frozen=True, slots=True)
class DirectorySpec:
    """One SED directory book: path + LLM routing copy + default query."""

    id: DirectoryId
    category: DirectoryCategory
    title: str
    path: str
    when_to_use: str
    do_not_use_for: str
    returns: str
    cite: str
    default_query: Mapping[str, str | int | bool] = field(default_factory=dict)
    related_tools: tuple[str, ...] = ("search_directory",)
    wired: bool = True
    requires_doc_category: bool = False
    # SoT: GET {detail_base}/fts-name?fts= → top-1 DTO or 404 (not a page).
    supports_fts_name: bool = False

    def as_list_row(self) -> dict[str, object]:
        """Public row for ``list_directories`` (no SED I/O)."""
        return {
            "id": self.id.value,
            "category": self.category.value,
            "title": self.title,
            "path": self.path,
            "when_to_use": self.when_to_use,
            "do_not_use_for": self.do_not_use_for,
            "returns": self.returns,
            "wired": self.wired,
            "requires_doc_category": self.requires_doc_category,
            "supports_fts_name": self.supports_fts_name,
            "related_tools": list(self.related_tools),
        }
