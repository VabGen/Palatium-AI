# mcp_servers/edms/edms_adapter/directories/specs/informational.py

"""Informational SED directories (control types, document kinds, correspondents)."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.directories.types import (
    DirectoryCategory,
    DirectoryId,
    DirectorySpec,
)

SPECS: tuple[DirectorySpec, ...] = (
    DirectorySpec(
        id=DirectoryId.CONTROL_TYPE,
        category=DirectoryCategory.INFORMATIONAL,
        title="Типы контроля",
        path="/api/control-type",
        when_to_use=("Нужен id типа контроля поручения/документа (срочный, обычный и т.п.) для фильтра или заполнения карточки."),
        do_not_use_for="Не для поиска самих документов — search_documents; не BPMN-маршруты.",
        returns="id + name (+ active)",
        cite="ControlTypeController api/control-type",
        related_tools=("search_directory", "search_documents"),
    ),
    DirectorySpec(
        id=DirectoryId.STORAGE_PERIOD,
        category=DirectoryCategory.INFORMATIONAL,
        title="Сроки хранения дел",
        path="/api/storage-period",
        when_to_use="Нужен срок хранения номенклатуры/дела (код/наименование) при архивной карточке.",
        do_not_use_for="Не для списка документов в архиве — search_documents с doc_in_archive.",
        returns="id + name/code",
        cite="StoragePeriodController api/storage-period",
        related_tools=("search_directory",),
    ),
    DirectorySpec(
        id=DirectoryId.DOCUMENT_TYPE,
        category=DirectoryCategory.INFORMATIONAL,
        title="Виды документов",
        path="/api/document-type",
        when_to_use=("Нужен UUID вида документа (приказ, письмо, договор…) для фильтра РКК, профиля или создания карточки."),
        do_not_use_for="Не полнотекстовый поиск содержимого — search_documents; не OAIS SMDO doc-type.",
        returns="id + typeName/name",
        cite="DocumentTypeController api/document-type",
        related_tools=("search_directory", "search_documents"),
    ),
    DirectorySpec(
        id=DirectoryId.DELIVERY_METHOD,
        category=DirectoryCategory.INFORMATIONAL,
        title="Способы доставки",
        path="/api/delivery-method",
        when_to_use=("Нужен способ доставки/канала (почта, курьер, СМДО/АИСМВ); точное имя из письма — match_mode=fts."),
        do_not_use_for="Не для пакетов АИСМВ — aismv_org_package; не для поиска документов.",
        returns="id + deliveryName",
        cite="DeliveryMethodController api/delivery-method (+ /fts-name)",
        related_tools=("search_directory",),
        supports_fts_name=True,
    ),
    DirectorySpec(
        id=DirectoryId.CORRESPONDENT,
        category=DirectoryCategory.INFORMATIONAL,
        title="Адресаты и корреспонденты",
        path="/api/correspondent",
        when_to_use=(
            "Нужен id корреспондента/контрагента для фильтра или поля РКК; "
            "имя из файла/почты — сначала match_mode=fts, иначе list search=."
        ),
        do_not_use_for="Не сотрудники СЭД — search_employees; не группы корреспондентов — correspondent_group.",
        returns="id + name",
        cite="CorrespondentController api/correspondent (+ /fts-name)",
        related_tools=("search_directory", "search_documents"),
        supports_fts_name=True,
    ),
    DirectorySpec(
        id=DirectoryId.CORRESPONDENT_GROUP,
        category=DirectoryCategory.INFORMATIONAL,
        title="Группы адресатов и корреспондентов",
        path="/api/correspondent-group",
        when_to_use="Нужна группа рассылки/каталог корреспондентов целиком, не один контрагент.",
        do_not_use_for="Не одиночный корреспондент — correspondent; не группы пользователей СЭД — group.",
        returns="id + name",
        cite="CorrespondentGroupController api/correspondent-group",
        related_tools=("search_directory",),
    ),
)
