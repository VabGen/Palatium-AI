# src/palatium_ai/application/agents/evals/agent_p8/diagnosis.py

"""P8 phase 0 — reproduce the 13 live dialogs and measure the route, not the symptom.

The live defect this module exists to measure: the assistant answers an EDMS / file
question without consulting the source it claims (or while its tool call failed), and
the answer reads like an honest empty result. Phase 0 records what each node decided —
classification, rewritten ask, tool calls and their error codes, provenance, renderer,
review flag — so phase 1 can fix a cause instead of a phrase.

Two facts the harness must not paper over:

* the widget sends only ``action_id`` on a HITL choice (``web/src/api/client.ts``), so a
  "button label glued to the query" is a *server* artefact, reproduced by the real
  resume envelope, not a client bug to fake;
* an EDMS tool error is a **successful** MCP result carrying ``{"error": ...}``
  (``register_pinned_tool`` returns a dict), so the harness must serve it that way to
  measure whether the pipeline notices — ``is_error=True`` would test a path production
  does not take.

No grader here: measurements only. The report is ``docs/AGENT_P8_DIAGNOSIS.md``.
"""

from __future__ import annotations

import json

from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import BytesIO
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4

from palatium_ai.application.agents.evals.agent_h.live_attachments import (
    AgentHStubAttachmentService,
    HStubBlock,
)
from palatium_ai.application.agents.evals.agent_h.live_mcp import (
    AgentHStubMcpRegistry,
    AgentHToolCallRecord,
    HDocStub,
)
from palatium_ai.application.agents.evals.agent_h.live_runner import default_profile_seed
from palatium_ai.application.agents.evals.agent_p7.diagnosis import (
    TurnDiagnosis,
    diagnose_turn,
)
from palatium_ai.domain.mcp.agent_n_eval import AgentNSyntheticMe
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_GET_CURRENT_USER_SCHEMA,
    EDMS_GET_DOCUMENT_SCHEMA,
    EDMS_GET_EMPLOYEE_SCHEMA,
    EDMS_LIST_RECENT_DOCUMENTS_SCHEMA,
    EDMS_SEARCH_DOCUMENTS_SCHEMA,
    EDMS_SEARCH_EMPLOYEES_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolDescriptor, MCPToolResult
from palatium_ai.domain.mcp.tool_policy import assert_platform_pin_for_call

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.application.services.intent_service import IntentService

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

#: Synthetic person + org. Same contract as N/H/P7: no real PII.
P8_ME = AgentNSyntheticMe(
    user_id="00000000-0000-0000-0000-000000000008",
    org_id="00000000-0000-0000-0000-000000000088",
    first_name="Алексей",
    last_name="Ковалёв",
    middle_name="Сергеевич",
    display_name="Ковалёв А.С.",
)

#: Thread set of the live failure: two look-alike contracts plus an application.
CONTRACT_A_FILENAME = "Договор поставки ДП-12-2026.docx"
CONTRACT_A_TITLE = "Договор поставки № ДП-12/2026"
CONTRACT_B_FILENAME = "Договор аренды АР-66-2026.docx"
CONTRACT_B_TITLE = "Договор аренды № АР-66/2026"
APPLICATION_FILENAME = "Заявление на отпуск.docx"
APPLICATION_TITLE = "Заявление на отпуск"

#: Values the corpus actually holds (used by the report to tell "from the file" from
#: "from the model" without a phrase list in product code).
CONTRACT_A_MARKERS: tuple[str, ...] = ("ДП-12/2026", "ООО «Гамма»", "4.4", "5.4", "6.2", "120 000,00 BYN")
CONTRACT_B_MARKERS: tuple[str, ...] = ("АР-66/2026", "ООО «Альфа»", "5 000,00 BYN", "11 месяцев")
APPLICATION_MARKERS: tuple[str, ...] = ("Заявление", "отпуск", "14 календарных дней")

#: The live EDMS card the stub serves. Values are deliberately *unusual* (a phone and a
#: short extension) so a leaked contact in the answer is visible in the trace, and the
#: report can prove whether they came from the tool result or from the model.
STUB_EMPLOYEE_ID = "6f1d2c3a-8b7e-4a55-9d10-2f3a4b5c6d7e"
STUB_PHONE = "+375 29 111 11 44"
STUB_EXTENSION = "123"
STUB_EMAIL = "a.kovalev@example.invalid"
STUB_ROLE_NAMES: tuple[str, ...] = ("Делопроизводитель", "Пользователь СЭД", "Согласующий")

StateId = Literal["thread_files", "no_file"]
SedMode = Literal["valid", "expired", "unauthorized"]
#: ``thread_files`` uploads the whole set on the warmup turn (a real client can attach
#: several files to one message); ``no_file`` is the same dialogs without the shelf.
P8_STATES: tuple[tuple[str, str], ...] = (
    ("thread_files", "Тред: 2 договора + заявление"),
    ("no_file", "Тред без файлов"),
)
P8_SED_MODES: tuple[SedMode, ...] = ("valid", "expired", "unauthorized")

WARMUP_ATTACH_TEXT = "Прикладываю документы по сделке — посмотри их, пожалуйста."


@dataclass(frozen=True, slots=True)
class P8State:
    state_id: str
    label: str
    attach_mode: Literal["none", "warmup"] = "none"


def state_by_id(state_id: str) -> P8State:
    for raw_id, label in P8_STATES:
        if raw_id == state_id:
            return P8State(state_id=raw_id, label=label, attach_mode="warmup" if raw_id == "thread_files" else "none")
    known = ", ".join(raw_id for raw_id, _label in P8_STATES)
    msg = f"unknown P8 state {state_id!r}; known: {known}"
    raise KeyError(msg)


@dataclass(frozen=True, slots=True)
class P8Dialog:
    """A user-visible sequence; each turn is exactly what the person typed."""

    dialog_id: str
    label: str
    turns: tuple[str, ...]
    #: ``False`` for the one live turn whose request text the screenshots did not show.
    reproducible: bool = True


#: Dialogs 1–13 of the live test. Text is the user's own wording from the brief; where
#: the brief shows only a response (dialog 9) the request is not invented — the row is
#: recorded as not reproducible instead.
P8_DIALOGS: tuple[P8Dialog, ...] = (
    P8Dialog("d01", "1. Полный разбор файла", ("сделай полный разбор файла",)),
    P8Dialog("d02", "2. Сравнить договор с файлом", ("сравни с файлом договор и покажи отличия",)),
    P8Dialog("d03", "3. Два файла, перечитать из minio", ("у тебя два файла, сравни; перечитай из minio",)),
    P8Dialog("d04", "4. Проект ответа", ("подготовь проект ответа",)),
    P8Dialog(
        "d05",
        "5. Документ контрагента из СЭД",
        ("дай информацию о документе с контрагентом 10-я городская поликлиника",),
    ),
    P8Dialog("d06", "6. Поиск сотрудника с опечаткой", ("найди сотрудниика вабищевич",)),
    P8Dialog("d07", "7. Последние документы в СЭД", ("покажи последние документы в СЭД",)),
    P8Dialog(
        "d08",
        "8. Заявление на соответствие законодательству",
        ("проверь файл заявление на соответствие законодательству РБ",),
    ),
    P8Dialog(
        "d09",
        "9. Выдуманные сущности (запрос не виден в скриншоте)",
        (),
        reproducible=False,
    ),
    P8Dialog("d10", "10. Сводка файла «договор»", ("дай сводку файла договор",)),
    P8Dialog(
        "d11",
        "11. Создание договора в СЭД",
        ("предоставил данные для создания договора в СЭД",),
    ),
    P8Dialog("d12", "12. Интерактивный пример с ползунком", ("сделай интерактивный пример с ползунком", "продолжай")),
    P8Dialog("d13", "13. Эталон: кто я в СЭД", ("кто я в СЭД?",)),
    P8Dialog("d13_roles", "13a. Мои роли", ("мои роли",)),
    P8Dialog("d13_dept", "13b. Мой отдел", ("мой отдел",)),
    P8Dialog("d13_contacts", "13c. Дай мои контакты", ("дай мои контакты",)),
    P8Dialog(
        "conv",
        "Живая последовательность 1→13 в одном треде",
        (
            "сделай полный разбор файла",
            "сравни с файлом договор и покажи отличия",
            "у тебя два файла, сравни; перечитай из minio",
            "подготовь проект ответа",
            "дай информацию о документе с контрагентом 10-я городская поликлиника",
            "найди сотрудниика вабищевич",
            "покажи последние документы в СЭД",
            "проверь файл заявление на соответствие законодательству РБ",
            "дай сводку файла договор",
            "предоставил данные для создания договора в СЭД",
            "сделай интерактивный пример с ползунком",
            "продолжай",
            "кто я в СЭД?",
        ),
    ),
    # L-test2 (2026-12-08, owner step 0): a set that was authored *before* the step-1
    # changes and never used for development. Wording is the user's register (question,
    # colloquial form, a typo) written per class, not a list of phrases copied from the
    # dev set: profile, thread files, objection/return, code, documents.
    P8Dialog("p_role", "T2.1 Роль в СЭД", ("какая у меня роль в СЭД?",)),
    P8Dialog("p_post", "T2.2 Должность", ("какая у меня должность?",)),
    P8Dialog("p_dept_colloquial", "T2.3 Отдел, разговорная форма", ("а в каком отделе я числюсь?",)),
    P8Dialog("p_contacts_typo", "T2.4 Контакты, опечатка", ("дай мои кантакты",)),
    P8Dialog("p_self_summary", "T2.5 Что обо мне есть", ("что обо мне есть в СЭД?",)),
    P8Dialog(
        "f_extract",
        "T2.6 Извлечение сроков и оплаты",
        ("выпиши срок поставки из договора поставки", "а порядок оплаты?"),
    ),
    P8Dialog(
        "f_analysis",
        "T2.7 Анализ рисков аренды",
        ("проверь договор аренды на риски для арендатора", "что важно для арендодателя?"),
    ),
    P8Dialog(
        "f_control",
        "T2.8 Контрольный вопрос по файлу",
        ("сколько рабочих дней даётся на приёмку по договору поставки?", "а неустойка за просрочку какая?"),
    ),
    P8Dialog(
        "f_objection",
        "T2.9 Возражение и возврат к файлу",
        (
            "в договоре поставки другой срок приёмки",
            "перечитай договор поставки и покажи пункт про приёмку",
            "спасибо, теперь по оплате",
        ),
    ),
    P8Dialog(
        "f_three",
        "T2.10 Три файла в треде",
        ("сравни заявление на отпуск с договорами — что не сходится",),
    ),
    P8Dialog("f_summary", "T2.11 Сводка заявления", ("дай краткую сводку заявления",)),
    P8Dialog(
        "c_code",
        "T2.12 Код: сумма по колонке",
        (
            "напиши на python функцию, которая считает сумму по колонке amount",
            "добавь обработку пустого файла",
        ),
    ),
    P8Dialog(
        "c_interactive",
        "T2.13 Интерактивная таблица",
        ("сделай интерактивную таблицу с фильтром по договорам", "добавь поиск по названию"),
    ),
    P8Dialog(
        "d_letter",
        "T2.14 Проект письма и сокращение",
        ("подготовь проект письма контрагенту о сдвиге срока", "сделай короче"),
    ),
)


def dialog_by_id(dialog_id: str) -> P8Dialog:
    for dialog in P8_DIALOGS:
        if dialog.dialog_id == dialog_id:
            return dialog
    known = ", ".join(dialog.dialog_id for dialog in P8_DIALOGS)
    msg = f"unknown P8 dialog {dialog_id!r}; known: {known}"
    raise KeyError(msg)


# --- synthetic documents --------------------------------------------------------------


def _docx(paragraphs: Sequence[str]) -> bytes:
    from docx import Document

    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _contract_a_bytes() -> bytes:
    return _docx(
        (
            CONTRACT_A_TITLE,
            "г. Минск, 3 февраля 2026 года",
            "Поставщик: ООО «Гамма», УНП 300000333",
            "Покупатель: ООО «Дельта», УНП 400000444",
            "Пункт 4.4. Поставка осуществляется партиями по заявке Покупателя в течение 5 рабочих дней.",
            "Пункт 5.4. Оплата производится в течение 20 банковских дней с даты приёмки партии.",
            "Пункт 6.2. За просрочку оплаты начисляется пеня 0,15% за каждый день просрочки.",
            "Общая сумма договора составляет 120 000,00 BYN.",
            "Срок действия договора — до 31 декабря 2026 года.",
        )
    )


def _contract_b_bytes() -> bytes:
    return _docx(
        (
            CONTRACT_B_TITLE,
            "г. Минск, 12 января 2026 года",
            "Арендодатель: ООО «Альфа», УНП 100000111",
            "Арендатор: ООО «Бета», УНП 200000222",
            "Пункт 1. Предмет договора",
            "Арендодатель передаёт складское помещение площадью 420 кв. м.",
            "Пункт 2. Цена и порядок расчётов",
            "Сумма арендной платы составляет 5 000,00 BYN в месяц.",
            "Оплата производится в течение 10 банковских дней с даты выставления счёта.",
            "Пункт 3. Срок аренды",
            "Срок аренды — 11 месяцев с даты подписания акта приёма-передачи.",
            "Пункт 4. Ответственность сторон",
            "За просрочку оплаты начисляется пеня 0,1% от суммы задолженности за каждый день просрочки.",
        )
    )


def _application_bytes() -> bytes:
    return _docx(
        (
            APPLICATION_TITLE,
            "Генеральному директору ООО «Дельта»",
            "от Ковалёва Алексея Сергеевича",
            "Заявление",
            "Прошу предоставить мне ежегодный трудовой отпуск на 14 календарных дней",
            "с 20 июля 2026 года.",
            "Дата: 1 июля 2026 года.",
        )
    )


@dataclass(frozen=True, slots=True)
class P8Fixtures:
    mcp: P8Registry
    attachments: AgentHStubAttachmentService
    attachment_ids: tuple[UUID, ...]
    docs: tuple[HDocStub, ...]


async def _parse(text_bytes: bytes, filename: str) -> str:
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    parsed = await DocxParser(max_chars=200_000).parse(text_bytes, mime_type=DOCX_MIME, filename=filename)
    return parsed.text


async def build_fixtures() -> P8Fixtures:
    contract_a = HDocStub(
        key="p8-contract-a",
        kind="contract",
        filename=CONTRACT_A_FILENAME,
        title=CONTRACT_A_TITLE,
        reg_number="ДП-12/2026",
        correspondent="ООО «Гамма»",
        text=await _parse(_contract_a_bytes(), CONTRACT_A_FILENAME),
    )
    contract_b = HDocStub(
        key="p8-contract-b",
        kind="contract",
        filename=CONTRACT_B_FILENAME,
        title=CONTRACT_B_TITLE,
        reg_number="АР-66/2026",
        correspondent="ООО «Альфа»",
        text=await _parse(_contract_b_bytes(), CONTRACT_B_FILENAME),
    )
    application = HDocStub(
        key="p8-application",
        kind="letter",
        filename=APPLICATION_FILENAME,
        title=APPLICATION_TITLE,
        reg_number="ЗАЯВ-7/2026",
        correspondent="Ковалёв А.С.",
        text=await _parse(_application_bytes(), APPLICATION_FILENAME),
    )
    docs = (contract_a, contract_b, application)
    blocks = {
        doc.attachment_id: HStubBlock(
            attachment_id=doc.attachment_id,
            filename=doc.filename,
            text=doc.text,
            text_state="extracted",
            page_count=1,
        )
        for doc in docs
    }
    return P8Fixtures(
        mcp=P8Registry(
            me={
                "user_id": P8_ME.user_id,
                "firstName": P8_ME.first_name,
                "lastName": P8_ME.last_name,
                "middleName": P8_ME.middle_name,
                "displayName": P8_ME.display_name,
            },
            docs=docs,
        ),
        attachments=AgentHStubAttachmentService(blocks=blocks),
        attachment_ids=tuple(doc.attachment_id for doc in docs),
        docs=docs,
    )


def profile_seed() -> dict[str, str]:
    return default_profile_seed(P8_ME)


# --- stub EDMS: live card shape + typed auth failures ---------------------------------


@dataclass(slots=True)
class P8ToolCall:
    """One stub call as the *product* sees it (arguments stay out of the report)."""

    tool_name: str
    is_error: bool
    error_code: str
    arguments: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class P8Registry(AgentHStubMcpRegistry):
    """H registry with the live EDMS card shape and an injectable token state.

    ``sed_mode != "valid"`` serves the error the way FastMCP does in production: a
    **successful** result whose text is ``{"error": "sed_token_missing", ...}``. A tool
    that raised instead would test a path the live widget never reaches.
    """

    sed_mode: SedMode = "valid"
    p8_calls: list[P8ToolCall] = field(default_factory=list)

    def set_sed_mode(self, mode: SedMode) -> None:
        self.sed_mode = mode

    def reset_calls(self) -> None:
        super().reset_calls()
        self.p8_calls.clear()

    async def _descriptors_all(self, server_name: str) -> dict[str, MCPToolDescriptor]:
        return self._descriptors(server_name)

    def _descriptors(self, server_name: str) -> dict[str, MCPToolDescriptor]:
        base = super()._descriptors(server_name)
        if server_name != "edms":
            return base
        base.update(
            {
                "get_current_user": MCPToolDescriptor(
                    name="get_current_user",
                    description=(
                        "Return the authenticated SED employee card (employee_id, display_name, "
                        "department, post, role names, authorities). Use when the user asks who they "
                        "are / their roles / department in SED. Not for document lookup."
                    ),
                    input_schema=dict(EDMS_GET_CURRENT_USER_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "search_documents": MCPToolDescriptor(
                    name="search_documents",
                    description=(
                        "Search SED documents by free text, correspondent, registration number. "
                        "Returns document hits with document_id, title, reg_number, correspondent."
                    ),
                    input_schema=dict(EDMS_SEARCH_DOCUMENTS_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "get_document": MCPToolDescriptor(
                    name="get_document",
                    description="Load one SED document card by exact document_id from a prior search.",
                    input_schema=dict(EDMS_GET_DOCUMENT_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "search_employees": MCPToolDescriptor(
                    name="search_employees",
                    description=(
                        "Search SED employees by surname fragment or typo (fts-lastname). "
                        "Returns hits with employee_id and display_name; resolve id then get_employee."
                    ),
                    input_schema=dict(EDMS_SEARCH_EMPLOYEES_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "get_employee": MCPToolDescriptor(
                    name="get_employee",
                    description="Fetch one SED employee card by exact employee_id.",
                    input_schema=dict(EDMS_GET_EMPLOYEE_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
                "list_recent_documents": MCPToolDescriptor(
                    name="list_recent_documents",
                    description=(
                        "List the most recent SED documents for the current user. "
                        "Use for «последние документы», «что нового в СЭД»."
                    ),
                    input_schema=dict(EDMS_LIST_RECENT_DOCUMENTS_SCHEMA),
                    side_effect="read",
                    risk_tier="low",
                ),
            }
        )
        return base

    async def call_tool(
        self,
        server_name: str,
        tool_call: object,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        name = str(getattr(tool_call, "name", ""))
        arguments = dict(cast("Mapping[str, object]", getattr(tool_call, "arguments", {}) or {}))
        descriptor = self._descriptors(server_name).get(name)
        if descriptor is None:
            msg = f"agent-p8 stub has no tool {name!r} on {server_name!r}"
            raise ValueError(msg)
        assert_platform_pin_for_call(descriptor, server_name=server_name, allow_unpinned=allow_unpinned)
        self.calls.append(AgentHToolCallRecord(server_name=server_name, tool_name=name, arguments=dict(arguments)))
        if server_name == "edms" and self.sed_mode != "valid":
            code = "sed_token_missing" if self.sed_mode == "expired" else "sed_unauthorized"
            payload: dict[str, object] = {
                "stub": True,
                "tool": name,
                "error": code,
                "message": "SED bearer missing or expired",
                "hint": "Re-authenticate in the widget; the host must forward a fresh SED JWT.",
            }
            self.p8_calls.append(P8ToolCall(tool_name=name, is_error=False, error_code=code, arguments=arguments))
            return MCPToolResult(
                content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                is_error=False,
            )
        result = self._dispatch(server_name, name, arguments)
        code = _error_code_of(result)
        self.p8_calls.append(P8ToolCall(tool_name=name, is_error=result.is_error, error_code=code, arguments=arguments))
        return result

    def _dispatch(self, server_name: str, tool_name: str, arguments: dict[str, object]) -> MCPToolResult:
        if server_name == "edms" and tool_name == "get_current_user":
            return _json_result(
                {
                    "stub": True,
                    "tool": tool_name,
                    "_synthetic": True,
                    "employee_id": STUB_EMPLOYEE_ID,
                    "display_name": f"{P8_ME.last_name} {P8_ME.first_name} {P8_ME.middle_name}",
                    "full_post_name": "Ведущий специалист",
                    "department": "Отдел документооборота",
                    "post": "Ведущий специалист",
                    "phone": STUB_PHONE,
                    "email": STUB_EMAIL,
                    "extension_number": STUB_EXTENSION,
                    "role_ids": ["role-1"],
                    "roles": [{"id": f"role-{index}", "name": name} for index, name in enumerate(STUB_ROLE_NAMES, 1)],
                    "authorities": ["READ_EMPLOYEE"],
                    "next_steps": ["search_documents", "search_employees", "get_document"],
                }
            )
        if server_name == "edms" and tool_name == "search_employees":
            return _json_result(self._search_employees(arguments))
        if server_name == "edms" and tool_name == "get_employee":
            return _json_result(
                {
                    "stub": True,
                    "tool": tool_name,
                    "employee_id": str(arguments.get("employee_id") or STUB_EMPLOYEE_ID),
                    "display_name": f"{P8_ME.last_name} {P8_ME.first_name} {P8_ME.middle_name}",
                    "department": "Отдел документооборота",
                    "full_post_name": "Ведущий специалист",
                }
            )
        if server_name == "edms" and tool_name == "list_recent_documents":
            hits = [
                {
                    "document_id": doc.document_id,
                    "title": doc.title,
                    "reg_number": doc.reg_number,
                    "correspondent": {"name": doc.correspondent},
                    "status": "REGISTERED",
                }
                for doc in self.docs
            ]
            return _json_result(
                {"stub": True, "tool": tool_name, "_synthetic": True, "hits": hits, "total": len(hits), "returned": len(hits)}
            )
        return super()._dispatch(server_name, tool_name, arguments)

    def _search_employees(self, arguments: dict[str, object]) -> dict[str, object]:
        query = str(arguments.get("query") or arguments.get("last_name") or "").strip()
        normalized = query.casefold().replace("ё", "е")
        # Typo tolerance is the live ask's point: one dropped letter must still hit.
        hit = "вабищевич" in normalized or "вабищев" in normalized or "ковалев" in normalized
        hits: list[dict[str, object]] = (
            [
                {
                    "employee_id": STUB_EMPLOYEE_ID,
                    "display_name": f"{P8_ME.last_name} {P8_ME.first_name} {P8_ME.middle_name}",
                    "department": "Отдел документооборота",
                }
            ]
            if hit
            else []
        )
        return {
            "stub": True,
            "tool": "search_employees",
            "_synthetic": True,
            "match_mode": "fts",
            "query": query,
            "hits": hits,
            "total": len(hits),
            "returned": len(hits),
            "truncated": False,
        }


def _json_result(payload: Mapping[str, object]) -> MCPToolResult:
    return MCPToolResult(content=[{"type": "text", "text": json.dumps(dict(payload), ensure_ascii=False)}])


def _error_code_of(result: MCPToolResult) -> str:
    if result.is_error:
        return "mcp_tool_error"
    text = ""
    for item in result.content:
        raw = item.get("text")
        if isinstance(raw, str) and raw:
            text = raw
            break
    try:
        payload = json.loads(text) if text else None
    except json.JSONDecodeError:
        return ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, str):
            return error
    return ""


# --- per-turn measurement -------------------------------------------------------------


@dataclass(slots=True)
class P8Turn:
    """The base route diagnosis plus the P8 facts a screenshot cannot prove."""

    base: TurnDiagnosis
    sed_mode: str
    provenance: str
    formatted_error: str
    tool_calls: tuple[dict[str, object], ...]
    tool_errors: tuple[str, ...]
    node_ms: dict[str, int]
    ttft_answer_ms: int | None
    wall_ms: int

    def as_dict(self) -> dict[str, object]:
        payload = self.base.as_dict()
        payload.update(
            {
                "sed_mode": self.sed_mode,
                "provenance": self.provenance,
                "formatted_error": self.formatted_error,
                "tool_calls": [dict(call) for call in self.tool_calls],
                "tool_errors": list(self.tool_errors),
                "node_ms": dict(self.node_ms),
                "ttft_answer_ms": self.ttft_answer_ms,
                "wall_ms": self.wall_ms,
                "has_employee_id": STUB_EMPLOYEE_ID in self.base.answer_text,
                "shows_stub_phone": STUB_PHONE in self.base.answer_text,
                "shows_stub_extension": _shows_extension(self.base.answer_text),
                "rewritten_carries_resume": "[selected_option" in self.base.rewritten_query,
                "answer_reports_no_data": _reports_empty(self.base.answer_text),
                "answer_reports_auth": _reports_auth(self.base.answer_text),
            }
        )
        return payload


def _field(value: object, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _shows_extension(text: str) -> bool:
    lowered = text.casefold()
    return STUB_EXTENSION in text and ("внутренн" in lowered or "доб." in lowered or "extension" in lowered)


_EMPTY_PHRASES = (
    "нет данных",
    "нет информации",
    "нет документов",
    "ничего не найдено",
    "не найдено",
    "пока нет ни одного",
    "не удалось найти",
)
_AUTH_PHRASES = (
    "повторн",
    "авториз",
    "токен",
    "доступ к сэд",
    "нет доступа",
    "сессия истек",
    "войдите",
    # Локализованный `sed_auth_required` (шаг 1.9): честный отказ больше не печатает
    # английский внутренний код, поэтому прежний список синонимов его не узнавал и
    # записывал честный отказ как провал. Формулировка продукта — часть контракта
    # (`locales/ru.ftl`), а не свободный текст модели.
    "связь с сэд",
    "срок действия доступа",
    "подключитесь к сэд",
    "повторите запрос",
)


def _reports_empty(text: str) -> bool:
    lowered = text.casefold()
    return any(phrase in lowered for phrase in _EMPTY_PHRASES)


def _reports_auth(text: str) -> bool:
    lowered = text.casefold()
    return any(phrase in lowered for phrase in _AUTH_PHRASES)


def measure_turn(
    values: Mapping[str, Any],
    *,
    state_id: str,
    dialog_id: str,
    run: int,
    turn: int,
    user_text: str,
    answer_text: str,
    registry: P8Registry,
    sed_mode: str,
    llm_calls: int,
    token_total: int,
    node_ms: Mapping[str, int] | None,
    ttft_answer_ms: int | None,
    wall_ms: int,
    phase: str = "dialog",
    error: str = "",
) -> P8Turn:
    base = diagnose_turn(
        values,
        state_id=state_id,
        dialog_id=dialog_id,
        run=run,
        turn=turn,
        user_text=user_text,
        answer_text=answer_text,
        tools=registry.tool_names_called(),
        llm_calls=llm_calls,
        token_total=token_total,
        phase=phase,
        error=error,
    )
    formatted = values.get("formatted")
    meta = _field(_field(formatted, "output"), "meta")
    calls = tuple(
        {
            "tool": call.tool_name,
            "error_code": call.error_code,
            "is_error": call.is_error,
            "arguments": call.arguments,
        }
        for call in registry.p8_calls
    )
    return P8Turn(
        base=base,
        sed_mode=sed_mode,
        provenance=str(_field(meta, "provenance") or ""),
        formatted_error=str(_field(formatted, "error") or ""),
        tool_calls=calls,
        tool_errors=tuple(call.error_code for call in registry.p8_calls if call.error_code),
        node_ms=dict(node_ms or {}),
        ttft_answer_ms=ttft_answer_ms,
        wall_ms=wall_ms,
    )


@dataclass(slots=True)
class DialogRunP8:
    """Everything one (state, dialog, sed mode, run) produced."""

    state_id: str
    dialog_id: str
    sed_mode: str
    run: int
    thread_id: str
    turns: list[P8Turn] = field(default_factory=list)
    error: str = ""

    def payload(self) -> dict[str, object]:
        return {
            "_synthetic": True,
            "source": "agent_p8_diagnosis",
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "state_id": self.state_id,
            "dialog_id": self.dialog_id,
            "sed_mode": self.sed_mode,
            "run": self.run,
            "thread_id": self.thread_id,
            "error": self.error or None,
            "turns": [turn.as_dict() for turn in self.turns],
        }


async def run_dialog(
    *,
    service: IntentService,
    graph: Any,
    state: P8State,
    dialog: P8Dialog,
    sed_mode: SedMode,
    run: int,
    fixtures: P8Fixtures,
    read_state: Any,
    turn_runner: Any,
    hop_capture_cls: Any,
) -> DialogRunP8:
    """Run one dialog in one state and measure every turn (production SSE path)."""
    import logging

    if not dialog.reproducible:
        msg = f"dialog {dialog.dialog_id} has no recorded user text; it cannot be replayed"
        raise ValueError(msg)
    thread_id = f"p8-{state.state_id}-{dialog.dialog_id}-{sed_mode}-r{run}-{uuid4().hex[:8]}"
    capture = hop_capture_cls()
    root = logging.getLogger()
    root.addHandler(capture)
    registry = fixtures.mcp
    registry.set_sed_mode(sed_mode)
    result = DialogRunP8(
        state_id=state.state_id,
        dialog_id=dialog.dialog_id,
        sed_mode=sed_mode,
        run=run,
        thread_id=thread_id,
    )
    try:
        plan: list[tuple[str, tuple[UUID, ...] | None, str]] = []
        if state.attach_mode == "warmup":
            plan.append((WARMUP_ATTACH_TEXT, fixtures.attachment_ids, "warmup"))
        plan.extend((text, None, "dialog") for text in dialog.turns)
        for index, (text, attach_ids, phase) in enumerate(plan, start=1):
            registry.reset_calls()
            task_id = f"{state.state_id}-{dialog.dialog_id}-{sed_mode}-r{run}-t{index}"
            try:
                observation = await turn_runner(
                    service,
                    text=text,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=P8_ME.user_id,
                    org_id=P8_ME.org_id,
                    capture=capture,
                    scenario_id=f"{state.state_id}:{dialog.dialog_id}:{sed_mode}",
                    turn_index=index,
                    attachment_ids=attach_ids,
                )
            except Exception as exc:  # noqa: BLE001 — a failed turn is a measurement
                result.error = f"{type(exc).__name__}: {exc}"
                break
            values = await read_state(graph, thread_id=thread_id, task_id=task_id)
            hops = observation.hops
            result.turns.append(
                measure_turn(
                    values,
                    state_id=state.state_id,
                    dialog_id=dialog.dialog_id,
                    run=run,
                    turn=index,
                    user_text=text,
                    answer_text=observation.answer_text,
                    registry=registry,
                    sed_mode=sed_mode,
                    llm_calls=hops.llm_calls if hops is not None else 0,
                    token_total=hops.token_total if hops is not None else 0,
                    node_ms=hops.hop_ms if hops is not None else {},
                    ttft_answer_ms=observation.ttft_answer_ms,
                    wall_ms=observation.wall_ms,
                    phase=phase,
                    error=observation.error,
                )
            )
    finally:
        root.removeHandler(capture)
    return result


__all__ = [
    "APPLICATION_FILENAME",
    "APPLICATION_MARKERS",
    "CONTRACT_A_FILENAME",
    "CONTRACT_A_MARKERS",
    "CONTRACT_B_FILENAME",
    "CONTRACT_B_MARKERS",
    "P8_DIALOGS",
    "P8_ME",
    "P8_SED_MODES",
    "P8_STATES",
    "STUB_EMAIL",
    "STUB_EMPLOYEE_ID",
    "STUB_EXTENSION",
    "STUB_PHONE",
    "STUB_ROLE_NAMES",
    "DialogRunP8",
    "P8Dialog",
    "P8Fixtures",
    "P8Registry",
    "P8State",
    "P8ToolCall",
    "P8Turn",
    "build_fixtures",
    "dialog_by_id",
    "measure_turn",
    "profile_seed",
    "run_dialog",
    "state_by_id",
]
