from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.employee import (
    AccessGriefDto,
    MiniUserInfoDto,
    UserInfoDto,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    CreateType,
    DocCategory,
    DocumentStatus,
    FormMeetingType,
    RequiredFieldEnum,
)
from mcp_servers.edms.edms_adapter.models.reference import (
    CurrencyDto,
    DeliveryMethodDto,
    InvestmentProgramDto,
    RegistrationJournalDto,
)

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import (
        AttachmentDocumentDto,
    )
    from mcp_servers.edms.edms_adapter.models.document.card_profile import DocumentFormDto
    from mcp_servers.edms.edms_adapter.models.document.card_recipients import (
        DocumentRecipientDto,
        DocumentUserColorDto,
        DocumentUserPropsDto,
    )
    from mcp_servers.edms.edms_adapter.models.document.control import (
        ControlDto,
        DocumentAppealDto,
        DocumentPreNomenclatureDto,
    )
    from mcp_servers.edms.edms_adapter.models.document.misc import (
        AdditionalDocumentDto,
        DocumentQuestionDto,
    )
    from mcp_servers.edms.edms_adapter.models.document.permissions import DocumentAccessEntryDto
    from mcp_servers.edms.edms_adapter.models.document.process import (
        AutoControl,
        DocumentProcessDto,
        DocumentResponsibleExecutorDto,
        IntroductionDto,
        TaskDto,
    )


class DocumentTypeDto(EdmsBaseDto):
    id: int | None = None
    type_name: str | None = None
    doc_category_const: DocCategory | None = None
    document_appeal: DocumentAppealDto | None = None
    active: bool | None = None
    object_type: str | None = Field(None, max_length=3, min_length=3, description="вид по таблицы 2 окб")
    create_date: datetime | None = None


class DocumentDto(EdmsBaseDto):
    id: Annotated[UUID | None, Field(description="Идентификатор документа")] = None
    organization_id: str | None = None
    doc_category_constant: DocCategory | None = Field(None, alias="docCategoryConstant")
    doc_category_const: DocCategory | None = Field(None, alias="docCategoryConst")
    create_date: Annotated[datetime | None, Field(description="Дата создания")] = None
    days_execution: Annotated[int | None, Field(description="Кол-во дней исполнения")] = None
    profile_name: str | None = None
    required_field: Annotated[list[RequiredFieldEnum] | None, Field(description="Список обязательных полей")] = None
    author: Annotated[UserInfoDto | None, Field(description="Автор документа")] = None
    responsible_executor: UserInfoDto | None = None
    status: Annotated[DocumentStatus | None, Field(description="Статус документа")] = None
    color: DocumentUserColorDto | None = None
    prev_status: Annotated[DocumentStatus | None, Field(description="Предыдущий статус")] = None
    reg_number: Annotated[str | None, Field(description="Регистрационный номер документа")] = None
    reserved_reg_number: Annotated[str | None, Field(description="Зарезервированный рег. номер")] = None
    reserved_reg_date: Annotated[datetime | None, Field(description="Дата резервирования рег. номера")] = None
    reg_date: Annotated[datetime | None, Field(description="Дата регистрации документа")] = None
    dsp_flag: Annotated[bool | None, Field(description="Признак ДСП")] = None
    pages: Annotated[int | None, Field(description="Кол-во страниц")] = None
    exemplar_number: Annotated[int | None, Field(description="Номер экземпляра")] = None
    short_summary: Annotated[str | None, Field(description="Краткое содержание")] = None
    summary: Annotated[str | None, Field(description="Текст документа")] = None
    correspondent_name: Annotated[str | None, Field(description="Наименование корреспондента")] = None
    out_reg_number: Annotated[str | None, Field(description="Исходящий регистрационный номер")] = None
    out_reg_date: Annotated[datetime | None, Field(description="Исходящая дата регистрации")] = None
    recipients: Annotated[bool | None, Field(description="Есть ли в документе адресаты")] = None
    profile_id: Annotated[UUID | None, Field(description="Идентификатор профиля")] = None
    document_version_id: Annotated[UUID | None, Field(description="Идентификатор версии")] = None
    control_flag: Annotated[bool | None, Field(description="Признак контроля")] = None
    remove_control: Annotated[bool | None, Field(description="Метка снятия с контроля")] = None
    journal_id: Annotated[UUID | None, Field(description="Идентификатор журнала регистрации")] = None
    document_type: Annotated[DocumentTypeDto | None, Field(description="Вид документа")] = None
    document_type_id: Annotated[int | None, Field(description="Идентификатор вида документа")] = None
    ref_doc_id: UUID | None = None
    ref_doc_org_id: str | None = None
    version_flag: bool | None = None
    formula: Annotated[list[str] | None, Field(description="Формула рег. номера")] = None
    task_list: Annotated[list[TaskDto] | None, Field(description="Список поручений")] = None
    delivery_method: Annotated[DeliveryMethodDto | None, Field(description="Способ получения")] = None
    delivery_method_id: int | None = None
    correspondent_id: Annotated[UUID | None, Field(description="Идентификатор корреспондент")] = None
    additional_pages: Annotated[str | None, Field(description="Кол-во листов приложений")] = None
    exemplar_count: Annotated[int | None, Field(description="Кол-во экземлпяров")] = None
    invest_program_id: Annotated[UUID | None, Field(description="Ид инвест программы")] = None
    investment_program: Annotated[InvestmentProgramDto | None, Field(description="Инвест программа")] = None
    received_doc_id: Annotated[UUID | None, Field(description="Идентификатор полученного в ответ документа")] = None
    answer_doc_id: Annotated[UUID | None, Field(description="Идентификатор созданного в ответ документа")] = None
    received_as_answer_by_doc: Annotated[DocumentDto | None, Field(description="Документ получен в ответ")] = None
    create_as_answer_by_doc: Annotated[DocumentDto | None, Field(description="Документ создан в ответ")] = None
    version: Annotated[DocumentVersionDto | None, Field(description="Версия документа")] = None
    process: Annotated[DocumentProcessDto | None, Field(description="Процесс документа")] = None
    process_id: UUID | None = None
    attachment_document: Annotated[list[AttachmentDocumentDto] | None, Field(description="Список вложений")] = None
    correspondent: Annotated[DocumentRecipientDto | None, Field(description="Корреспондент")] = None
    recipient_list: Annotated[list[DocumentRecipientDto] | None, Field(description="Список адресатов")] = None
    control: Annotated[ControlDto | None, Field(description="Контроль")] = None
    create_type: Annotated[CreateType | None, Field(description="Тип создания")] = None
    date_meeting: Annotated[datetime | None, Field(description="Дата совещания")] = None
    date_meeting_question: Annotated[datetime | None, Field(description="Дата заседания")] = None
    start_meeting: Annotated[datetime | None, Field(description="Время начала совещания")] = None
    end_meeting: Annotated[datetime | None, Field(description="Время завершения совещания")] = None
    place_meeting: Annotated[str | None, Field(description="Место совещания")] = None
    chairperson: Annotated[UserInfoDto | None, Field(description="Председатель")] = None
    secretary: Annotated[UserInfoDto | None, Field(description="Секретарь")] = None
    external_invitees: Annotated[str | None, Field(description="Внешние приглашенные")] = None
    invitees_count: Annotated[int | None, Field(description="Количество внутренних приглашенных")] = None
    addition: Annotated[bool | None, Field(description="Признак дополнения")] = None
    addition_meeting_question_id: Annotated[UUID | None, Field(description="Ид доп. заседания")] = None
    addition_meeting_question: Annotated[DocumentDto | None, Field(description="Документ доп. заседания")] = None
    form_meeting_type: Annotated[FormMeetingType | None, Field(description="Форма заседания")] = None
    number_question: Annotated[int | None, Field(description="Порядковый номер вопроса")] = None
    document_questions: Annotated[list[DocumentQuestionDto] | None, Field(description="Список вопросов")] = None
    has_question: Annotated[bool | None, Field(description="Отметка о наличии вопросов")] = None
    document_meeting_question_id: Annotated[UUID | None, Field(description="Ид документа заседание по вопросам")] = None
    document_meeting_question_org_id: Annotated[
        str | None, Field(description="Ид организации документа заседание по вопросам")
    ] = None
    document_meeting_question: Annotated[DocumentDto | None, Field(description="Документ заседание по вопросам")] = None
    who_addressed: Annotated[list[MiniUserInfoDto] | None, Field(description="Лист 'Кто подписал'")] = None
    write_off_affair_count: int | None = None
    pre_affair_count: int | None = None
    in_doc_signers: str | None = None
    country_name: str | None = None
    country_id: UUID | None = None
    introduction: list[IntroductionDto] | None = None
    introduction_count: int | None = None
    introduction_complete_count: int | None = None
    auto_control: AutoControl | None = None
    skip_registration: bool | None = None
    document_appeal: DocumentAppealDto | None = None
    responsible_executors: Annotated[
        list[DocumentResponsibleExecutorDto] | None,
        Field(description="Список ответственных"),
    ] = None
    has_responsible_executor: Annotated[bool | None, Field(description="Присутствие ответственных")] = None
    responsible_executors_count: Annotated[int | None, Field(description="количество ответственных")] = None
    document_links_count: Annotated[int | None, Field(description="Кол-во связей")] = None
    date_question: Annotated[datetime | None, Field(description="Дата заседания для вопроса")] = None
    comment_question: Annotated[str | None, Field(description="Комментарии для руководителя")] = None
    initiator: UserInfoDto | None = None
    pre_nomenclature_affairs: Annotated[
        list[DocumentPreNomenclatureDto] | None,
        Field(description="Список предварительных номенклатур"),
    ] = None
    registration_journal: RegistrationJournalDto | None = None
    who_signed: Annotated[UserInfoDto | None, Field(description="Кем подписан")] = None
    meeting_question_notify_count: int | None = None
    user_props: DocumentUserPropsDto | None = None
    note: str | None = None
    enable_access_grief: Annotated[bool | None, Field(description="Включение грифа доступа")] = None
    access_grief_id: Annotated[UUID | None, Field(description="Идентификатор грифа доступа")] = None
    access_grief: Annotated[AccessGriefDto | None, Field(description="Гриф доступа")] = None
    auto_routing: bool | None = None
    contract_sum: float | None = None
    contract_duration_start: datetime | None = None
    currency: CurrencyDto | None = None
    currency_id: UUID | None = None
    contract_signing_date: datetime | None = None
    contract_start_date: datetime | None = None
    contract_duration_end: datetime | None = None
    contract_agreement: bool | None = None
    contract_auto_prolongation: bool | None = None
    contract_typical: bool | None = None
    contract_number: str | None = None
    contract_date: datetime | None = None
    count_task: int | None = None
    task_project_count: int | None = None
    completed_task_count: int | None = None
    document_inventory_data: object | None = None
    current_bpmn_task_name: str | None = None
    document_form_definition: DocumentFormDto | None = None
    custom_fields: Annotated[dict[str, object] | None, Field(description="Пользовательские поля")] = None
    additional_documents: list[AdditionalDocumentDto] | None = None
    document_form_id: UUID | None = None
    journal_number: Annotated[int | None, Field(description="Номер журнала регистрации")] = None


class DocPermissionContainer(EdmsBaseDto):
    permissions: Annotated[list[DocumentAccessEntryDto] | None, Field(description="Список прав доступа")] = None
    context: Annotated[DocumentDto | None, Field(description="Контекст документа")] = None


class DocumentWithPermissions(EdmsBaseDto):
    document: DocumentDto
    permission: DocPermissionContainer


class DocumentPropertiesDto(EdmsBaseDto):
    id: UUID | None = None
    organization_id: str | None = None
    auto_control: AutoControl | None = None
    gtb_auto_routing_after_signing: bool | None = None
    auto_registration: bool | None = None
    formula: list[str] | None = None
    registration_audit: list[object] | None = None
    any_num: bool | None = None
    fields: object | None = None


class DocumentVersionDto(EdmsBaseDto):
    id: UUID | None = Field(None, description="Идентификатор версии")
    version: int | None = Field(None, description="Номер версии")
    create_date: datetime | None = None
    document_id: UUID | None = Field(None, description="Идентификатор документа")
    document: DocumentDto | None = Field(None, description="Документ")
    deleted: bool | None = None
