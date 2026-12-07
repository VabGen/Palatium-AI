from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import Field

from mcp_servers.edms.edms_adapter.models.common.base import EdmsBaseDto

if TYPE_CHECKING:
    from mcp_servers.edms.edms_adapter.models.document.attachments import (
        DocumentAttachmentSignEntry,
    )


class SimpleProcessAction(EdmsBaseDto):
    result: Annotated[
        bool,
        Field(description="Признак результата действия положительный/отрицательный"),
    ]
    employee_id: Annotated[
        UUID,
        Field(description="Идентификатор участника процесса от лица которого делается действие"),
    ]
    comment: Annotated[str | None, Field(description="Комментарий")] = None
    ignore_errors: Annotated[bool, Field(description="Признак игнорирования ошибок")] = False


class PaperworkProcessAction(SimpleProcessAction):
    profile_id: UUID | None = None


class ProcessActionWithSign(SimpleProcessAction):
    signs: list[DocumentAttachmentSignEntry] | None = None


class RedirectReviewProcessAction(EdmsBaseDto):
    employee_id: Annotated[
        UUID,
        Field(description="Идентификатор участника процесса от лица которого делается действие"),
    ]
    redirect_employee_id: Annotated[
        UUID,
        Field(description="ИД сотрудника котору будет выдан доступ к этапу рассмотрения"),
    ]
    comment: Annotated[str | None, Field(description="Комментарий")] = None


class RegistrationProcessRequest(EdmsBaseDto):
    employee_id: Annotated[UUID, Field(description="Идентификатор сотрудника")]
    ignore_errors: Annotated[bool, Field(description="Признак игнорирования ошибок")]
    reg_date: Annotated[datetime | None, Field(description="Рег. дата")] = None
    profile_id: Annotated[
        UUID | None,
        Field(description="ИД Профиля, если нужна регистрация другим профилем"),
    ] = None


class FreeRegistrationProcessRequest(EdmsBaseDto):
    employee_id: Annotated[UUID | None, Field(description="Идентификатор сотрудника")] = None
    reg_date: Annotated[datetime, Field(description="Рег. дата")]
    reg_num: Annotated[str, Field(description="Рег. номер", min_length=1)]
    journal_number: int | None = None
    ignore_errors: bool = False


class ReserveRegnumberRequest(EdmsBaseDto):
    ignore_errors: bool


class SmdoRegistrationReject(EdmsBaseDto):
    employee_id: Annotated[UUID, Field(description="Идентификатор сотрудника")]
    comment: Annotated[str, Field(description="Комментарий", min_length=1)]
