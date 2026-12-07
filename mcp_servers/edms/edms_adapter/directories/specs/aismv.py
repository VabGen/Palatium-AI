# mcp_servers/edms/edms_adapter/directories/specs/aismv.py

"""ФИС МВ / OAIS-SMDO directories."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

_PAGE = {"page": 0, "size": 32}

SPECS: tuple[DirectorySpec, ...] = (
    DirectorySpec(
        id=DirectoryId.OAIS_SMDO_SUBSCRIBER,
        category=DirectoryCategory.AISMV,
        title="Организации-абоненты СМДО",
        path="/api/oais-smdo-subscriber",
        when_to_use="Нужен абонент/организация СМДО (ФИС МВ) для маршрутизации пакетов.",
        do_not_use_for="Не корреспонденты Канцлера — correspondent; не build-setting.json SPA.",
        returns="id + name",
        cite="SmdoSubscriberController api/oais-smdo-subscriber",
        default_query=dict(_PAGE),
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.OAIS_SMDO_SED_TYPE,
        category=DirectoryCategory.AISMV,
        title="Виды ведомственных СЭД (СМДО)",
        path="/api/oais-smdo-sed-type",
        when_to_use="Нужен тип внешней/ведомственной СЭД в контуре СМДО.",
        do_not_use_for="Не статический build-setting.json фронта — только этот API.",
        returns="id + name",
        cite="SmdoSedTypeController api/oais-smdo-sed-type",
        default_query=dict(_PAGE),
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.OAIS_SMDO_FILE_TYPE,
        category=DirectoryCategory.AISMV,
        title="Типы файлов СМДО",
        path="/api/oais-smdo-file-type",
        when_to_use="Нужен тип файла пакета СМДО/АИСМВ.",
        do_not_use_for="Не виды документов Канцлера — document_type.",
        returns="id + name",
        cite="SmdoFileTypeController api/oais-smdo-file-type",
        default_query=dict(_PAGE),
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.OAIS_SMDO_DOC_TYPE,
        category=DirectoryCategory.AISMV,
        title="Виды документов СМДО",
        path="/api/oais-smdo-doc-type",
        when_to_use="Нужен вид документа в словаре СМДО (не локальный document_type).",
        do_not_use_for="Не api/document-type Канцлера — document_type.",
        returns="id + name",
        cite="SmdoDocTypeController api/oais-smdo-doc-type",
        default_query=dict(_PAGE),
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.AISMV_ORG_PACKAGE,
        category=DirectoryCategory.AISMV,
        title="Входящие пакеты АИСМВ",
        path="/api/aismv-org-package",
        when_to_use="Нужен список/поиск входящих пакетов АИСМВ организации.",
        do_not_use_for="Не поиск РКК — search_documents; не абоненты — oais_smdo_subscriber.",
        returns="id + package metadata",
        cite="AismvOrgPackageController api/aismv-org-package",
        default_query=dict(_PAGE),
        related_tools=("search_directory",),
    ),
)
