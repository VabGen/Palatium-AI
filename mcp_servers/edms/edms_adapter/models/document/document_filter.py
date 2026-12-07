from __future__ import annotations

from datetime import datetime
from uuid import UUID

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto
from mcp_servers.edms.edms_adapter.models.document.filters_enums import (
    DocumentFilterInclude,
    DocumentFilterIoOption,
)
from mcp_servers.edms.edms_adapter.models.enums import (
    CreateType,
    DeclarantType,
    DocCategory,
    DocumentStatus,
    SubmissionFormAppeal,
)


class DocumentFilter(EdmsBaseDto):
    id: UUID | None = None
    includes: list[DocumentFilterInclude] | None = None
    category_constants: list[DocCategory] | None = None
    document_type_ids: list[int] | None = None
    io_option: DocumentFilterIoOption = DocumentFilterIoOption.SELF_AND_IO
    document_type_names: list[str] | None = None
    reg_number: str | None = None
    create_type: CreateType | None = None
    date_reg_start: datetime | None = None
    date_reg_end: datetime | None = None
    short_summary: str | None = None
    author_id: UUID | None = None
    author_first_name: str | None = None
    author_last_name: str | None = None
    author_middle_name: str | None = None
    executor_signing_stage_id: UUID | None = None
    executor_signing_stage_first_name: str | None = None
    executor_signing_stage_last_name: str | None = None
    executor_signing_stage_middle_name: str | None = None
    out_reg_number: str | None = None
    recipient_ids: list[UUID] | None = None
    recipient_name: str | None = None
    recipient_name_or: str | None = None
    correspondent_ids: list[UUID] | None = None
    correspondent_name: str | None = None
    status: list[DocumentStatus] | None = None
    exclude_statuses: list[DocumentStatus] | None = None
    delivery_method: str | None = None
    delivery_method_id: int | None = None
    investment_program_ids: list[UUID] | None = None
    date_control_start: datetime | None = None
    date_control_end: datetime | None = None
    task_executor_ids: list[UUID] | None = None
    task_executor_first_name: str | None = None
    task_executor_last_name: str | None = None
    task_executor_middle_name: str | None = None
    date_task_start: datetime | None = None
    date_task_end: datetime | None = None
    author_current_user: bool | None = None
    process_executor_current_user: bool | None = None
    meeting_executor_current_user: bool | None = None
    meeting_question_executor_current_user: bool | None = None
    question_executor_current_user: bool | None = None
    contract_executor_current_user: bool | None = None
    control_user_current_user: bool | None = None
    introduction_current_user: bool | None = None
    additional_agreement_user: bool | None = None
    additional_agreement_all_user: bool | None = None
    signing_current_user: bool | None = None
    review_current_user: bool | None = None
    agreement_current_user: bool | None = None
    statement_current_user: bool | None = None
    task_executor_current_user: bool | None = None
    introduction_all_current_user: bool | None = None
    control_off_current_user: bool | None = None
    control_expire_current_user: bool | None = None
    control_expire_execution_current_user: bool | None = None
    execution_expire_current_user: bool | None = None
    execution_overdue_current_user: bool | None = None
    author_expire_execution_current_user: bool | None = None
    author_overdue_execution_current_user: bool | None = None
    smdo_wait_outgoing_user: bool | None = None
    user_color_is_null: bool | None = None
    user_color: str | None = None
    smdo_fail_outgoing_user: bool | None = None
    only_user_organization: bool | None = None
    organization_name: str | None = None
    fio_applicant: str | None = None
    applicant: str | None = None
    reg_number_and: str | None = None
    short_summary_and: str | None = None
    journal_id: UUID | None = None
    process_completed: bool | None = None
    has_reg_date: bool | None = None
    declarant_type: DeclarantType | None = None
    submission_form: list[SubmissionFormAppeal] | None = None
    repeat_identical: str | None = None
    affair_exist: bool | None = None
    out_reg_number_or: str | None = None
    correspondent_name_or: str | None = None
    author_last_name_or: str | None = None
    organization_name_or: str | None = None
    fio_applicant_or: str | None = None
    applicant_or: str | None = None
    citizen_type_id: UUID | None = None
    anonymous: bool | None = None
    collective: bool | None = None
    reasonably: bool | None = None
    region_id: UUID | None = None
    country_appeal_id: UUID | None = None
    district_id: UUID | None = None
    city_id: UUID | None = None
    receipt_date_start: datetime | None = None
    receipt_date_end: datetime | None = None
    reg_number_is_not_null: bool = False
    contract_agreement: bool | None = None
    contract_auto_prolongation: bool | None = None
    contract_typical: bool | None = None
    has_additional_document: bool | None = None
    recipient_id: UUID | None = None
    recipient_signed_from: datetime | None = None
    recipient_signed_to: datetime | None = None
    sign_date_from: datetime | None = None
    sign_date_to: datetime | None = None
    currency_ids: list[UUID] | None = None
    contract_sum_from: float | None = None
    contract_sum_to: float | None = None
    days_to_completion: int | None = None
    correspondent_recipient_id: UUID | None = None
    recipient_correspondent_id: UUID | None = None
    recipient_contract_number_or: str | None = None
    create_year: int | None = None
    pre_affair_id: UUID | None = None
    document_short: bool | None = None
    doc_in_archive: str | None = None
    create_date_start: datetime | None = None
    create_date_end: datetime | None = None
