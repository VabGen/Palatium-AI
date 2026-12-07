from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.enums import (
    AppealType,
    DeclarantType,
    SubmissionFormAppeal,
)
from mcp_servers.edms.edms_adapter.models.reference import (
    CitizenTypeDto,
    SolutionResultDto,
    SubjectDto,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.control_nomenclature import (
        NomenclatureAffairDto,
    )


class RepeatIdenticalAppealDto(EdmsBaseDto):
    id: UUID | None = None
    doc_id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    doc_org_id: str | None = None
    reg_number: str | None = None
    reg_date: datetime | None = None
    short_summary: str | None = None
    number: Annotated[int | None, Field(description="Номер повторного обращения")] = None
    repeat_appeal_group_id: Annotated[UUID | None, Field(description="Идентификатор группы")] = None
    type: Annotated[AppealType | None, Field(description="Тип повторных обращений")] = None
    deleted: bool = False


class DocumentAppealDto(EdmsBaseDto):
    country_appeal_id: Annotated[UUID | None, Field(description="Идентификатор страны заявителя")] = None
    country_appeal_name: Annotated[str | None, Field(description="Наименование страны заявителя")] = None
    receipt_date: Annotated[datetime | None, Field(description="Содержит дату поступления")] = None
    declarant_type: Annotated[DeclarantType | None, Field(description="Тип заявителя")] = None
    citizen_type_id: Annotated[UUID | None, Field(description="Идентификатор вида обращения")] = None
    citizen_type: CitizenTypeDto | None = None
    collective: Annotated[bool | None, Field(description="Признак коллективного обращения")] = None
    anonymous: Annotated[bool | None, Field(description="Признак анонимного обращения")] = None
    fio_applicant: Annotated[str | None, Field(description="Содержит Ф.И.О. заявителя")] = None
    city_id: Annotated[UUID | None, Field(description="Идентификатор города")] = None
    city_name: Annotated[str | None, Field(description="Город")] = None
    region_id: Annotated[UUID | None, Field(description="Идентификатор области")] = None
    region_name: Annotated[str | None, Field(description="Область")] = None
    district_id: Annotated[UUID | None, Field(description="Идентификатор района")] = None
    district_name: Annotated[str | None, Field(description="Район")] = None
    index: Annotated[str | None, Field(description="Индекс")] = None
    full_address: Annotated[str | None, Field(description="Содержит улицу, дом, корпус, квартиру")] = None
    phone: Annotated[str | None, Field(description="Контактный телефон")] = None
    email: Annotated[str | None, Field(description="e-mail заявителя")] = None
    organization_name: Annotated[str | None, Field(description="Наименование организации-заявителя")] = None
    signed: Annotated[str | None, Field(description="Ф.И.О. лица, подписавшего документ")] = None
    correspondent_org_number: Annotated[str | None, Field(description="Исходящий рег. номер организации-корреспондента")] = None
    date_doc_correspondent_org: Annotated[
        datetime | None,
        Field(description="Дата рег. номера организации-корреспондента"),
    ] = None
    subject_id: Annotated[UUID | None, Field(description="Идентификатор тематики")] = None
    subject: SubjectDto | None = None
    correspondent_appeal: Annotated[str | None, Field(description="Организация, переславшая обращение")] = None
    correspondent_appeal_id: UUID | None = None
    index_date_cover_letter: Annotated[str | None, Field(description="Дата и индекс сопроводительного письма")] = None
    repeat_identical_appeals: Annotated[
        list[RepeatIdenticalAppealDto] | None,
        Field(description="Повторные и идентичные обращения"),
    ] = None
    review_progress: Annotated[str | None, Field(description="Ход рассмотрения")] = None
    solution_result_id: Annotated[UUID | None, Field(description="Идентификатор результата решения")] = None
    solution_result: SolutionResultDto | None = None
    nomenclature_affair_id: Annotated[UUID | None, Field(description="Идентификатор номенклатуры дел")] = None
    nomenclature_affair: NomenclatureAffairDto | None = None
    reasonably: bool | None = None
    submission_form: SubmissionFormAppeal | None = None
