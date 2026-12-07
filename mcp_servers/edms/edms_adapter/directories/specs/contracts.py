# mcp_servers/edms/edms_adapter/directories/specs/contracts.py

"""Contract-related directories."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

SPECS: tuple[DirectorySpec, ...] = (
    DirectorySpec(
        id=DirectoryId.CURRENCY,
        category=DirectoryCategory.CONTRACTS,
        title="Валюты",
        path="/api/currency",
        when_to_use="Нужен код/id валюты суммы договора (CONTRACT).",
        do_not_use_for="Не типовые контрольные точки — typical_control_point; не поиск договоров — search_documents.",
        returns="id + name + code",
        cite="CurrencyController api/currency",
        related_tools=("search_directory", "search_documents"),
    ),
    DirectorySpec(
        id=DirectoryId.ADDITIONAL_DOCUMENT_TYPE,
        category=DirectoryCategory.CONTRACTS,
        title="Типы доп. документов",
        path="/api/additional-document-type",
        when_to_use="Нужен тип дополнительного документа к договору/РКК.",
        do_not_use_for="Не основной вид документа — document_type.",
        returns="id + name",
        cite="AdditionalDocumentTypeController api/additional-document-type",
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.TYPICAL_CONTROL_POINT,
        category=DirectoryCategory.CONTRACTS,
        title="Типовые контрольные точки",
        path="/api/typical-control-point",
        when_to_use="Нужен шаблон контрольной точки договора.",
        do_not_use_for="Не тип контроля поручения — control_type.",
        returns="id + name",
        cite="TypicalControlPointController api/typical-control-point",
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.TEMPLATE_CONTRACT,
        category=DirectoryCategory.CONTRACTS,
        title="Шаблоны договоров",
        path="/api/template-contract",
        when_to_use="Нужен шаблон текста/структуры договора.",
        do_not_use_for="Не печатные формы РКК — template; не BPMN — bpmn.",
        returns="id + name",
        cite="TemplateContractController api/template-contract",
        related_tools=("search_directory",),
    ),
)
