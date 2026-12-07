from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import DocCategory, DocumentProfileFilterInclude


class DocumentProfileFilter(EdmsBaseDto):
    name: Annotated[str | None, Field(description="Наименование профиля документа")] = None
    doc_type_name: Annotated[str | None, Field(description="Наименование вида документа")] = None
    doc_category_name: Annotated[str | None, Field(description="Наименование типа документа")] = None
    reg_journal_name: Annotated[str | None, Field(description="Наименование журнала регистрации")] = None
    active: Annotated[bool | None, Field(description="Признак активен ли профиль документа")] = None
    doc_type_id: Annotated[int | None, Field(description="Идентификатор вида документа")] = None
    doc_category_id: Annotated[UUID | None, Field(description="Идентификатор типа документа")] = None
    reg_journal_id: Annotated[UUID | None, Field(description="Идентификатор журнала регистрации")] = None
    correspondent_id: Annotated[UUID | None, Field(description="Идентификатор корреспондента")] = None
    doc_category_const: DocCategory | None = None
    with_access: Annotated[bool | None, Field(description="Только доступные профили по списку доступа")] = None
    includes: list[DocumentProfileFilterInclude] | None = None


class BpmnSearchRequest(EdmsBaseDto):
    doc_category: DocCategory | None = None
    search: Annotated[str | None, Field(description="Строка поиска")] = None
    active: Annotated[bool | None, Field(description="Признак активности")] = None
