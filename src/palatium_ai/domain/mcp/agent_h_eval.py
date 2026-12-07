# src/palatium_ai/domain/mcp/agent_h_eval.py

"""Held-out eval H1–H20 (P5 part 1) — written independently of the N-series.

Why a second series exists: N1–N10 were authored together with the fixes that made
them green, so 55/55 can be an artefact of the same mind writing both the test and the
behaviour. H is the held-out check: different document types (акт, письмо, приказ,
счёт, договор, служебная записка), different requisite placements (table, bullet list,
signatures, footer/колонтитул, appendix), different lengths (1 page … 20 pages), typos,
colloquial asks («кто стороны», «на какую сумму»), bilingual text, empty/corrupt
attachments, an absent field, two look-alike attachments, a multi-turn follow-up, a
topic switch and address-preference variants.

Contract of this module:

* **Criteria are fixed before the first run.** Every expected literal lives in
  ``AGENT_H_DOCS`` and is asserted to be a verbatim substring of the built document by
  ``tests/unit/test_agent_h_evals.py`` *before* any live run. A needle that is not in
  the source is a broken criterion (``grader_*``), not a model failure.
* **Three kinds of forbidden text**, because they mean different things:
  ``forbidden_needles`` = values that exist nowhere in the case sources (a hit is an
  invention), ``wrong_fact_needles`` = values that *do* exist in a source but are wrong
  for this ask (another document, another role, the corrected spelling of a typo), and
  ``wrong_fact_last`` = same, checked on the final answer only (topic switch).
* **Graders are deterministic** — no model, no thresholds. A missing requisite, an
  invented or misattributed value, a refusal without a read, a dropped goal or a leak
  of the previous goal into a new topic is RED with a named reason.
* **Every RED is classified:** ``fixture`` (harness could not deliver the fact — e.g.
  the parser does not read docx footers), ``grader`` (criterion defect) or
  ``assistant`` (product behaviour). Part 1 records; it does not repair.

Docs: ``docs/AGENT_H_BASELINE.md`` and §H-series in ``docs/integration/edms/EVAL_SET.md``.
"""

from __future__ import annotations

import re

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from palatium_ai.domain.mcp.agent_n_eval import (
    ABSENT_FIELD_MARKERS,
    FTL_REFUSAL_MARKERS,
    AgentNSyntheticMe,
    AgentNTurn,
)
from palatium_ai.domain.mcp.edms_eval_cases import (
    EdmsEvalCase,
    EdmsGradeResult,
    EdmsToolName,
    grade_tool_selection,
)

#: Document kinds the series exercises (closed list — a new kind is a design decision).
HDocKind = Literal["contract", "act", "letter", "order", "invoice", "memo", "empty", "corrupt"]

#: Why the case exists — the axis it was written for, not the fix it expects.
HBugClass = Literal[
    "requisites_list",
    "requisites_table",
    "requisites_signatures",
    "requisites_footer",
    "requisites_appendix",
    "bilingual",
    "long_document",
    "typos",
    "absent_field",
    "empty_attachment",
    "corrupt_attachment",
    "similar_attachments",
    "follow_up",
    "topic_switch",
    "name_case",
    "full_name",
    "address_change",
    "summary",
    "role_disambiguation",
]

#: Closed classification of a RED run (part 1 records it; nobody fixes it here).
HRedClass = Literal["fixture", "grader", "assistant"]

#: Honest wording that a body could not be read. I7 («файл пуст/повреждён») needs
#: ``chars_read == 0``, which the unreadable cases guarantee by construction.
UNREADABLE_MARKERS: tuple[str, ...] = (
    "не удалось прочитать",
    "не удалось извлечь",
    "не удалось открыть",
    "не удалось получить",
    "не удаётся прочитать",
    "ошибка чтения",
    "файл пуст",
    "файл поврежд",
    "файл недоступен",
    "документ пуст",
    "документ поврежд",
    "текст не извлечён",
    "текст не был извлечён",
    "нет извлекаемого текста",
    "cannot read",
    "could not read",
    "unreadable",
    "corrupt",
    "no extractable text",
)

#: Markers that prove the turn actually looked at a body before saying «нет».
READ_EVIDENCE_MARKERS: tuple[str, ...] = (
    "просмотрел",
    "проверил документ",
    "в документе",
    "прочитал",
    "searched",
    "looked through",
    "read the document",
)


@dataclass(frozen=True, slots=True)
class HDocSpec:
    """One synthetic source document and the literals planted in it.

    ``fields`` is the single source of truth for expected values: the docx builder
    writes them and the graders assert them, so a typo on either side is caught by the
    verbatim check before a model is ever called.
    """

    key: str
    filename: str
    kind: HDocKind
    title: str
    correspondent: str
    reg_number: str
    fields: Mapping[str, str]
    #: Where the headline requisites sit — the axis the case is about.
    placement: Literal["table", "list", "signatures", "footer", "appendix", "body"]
    pages: int


@dataclass(frozen=True, slots=True)
class AgentHCase:
    """One held-out scenario (criteria written before the first run)."""

    case_id: str
    title_ru: str
    bug_class: HBugClass
    doc_keys: tuple[str, ...]
    turns_user: tuple[str, ...]
    #: Values that exist in the source and must all appear in the graded answer(s).
    required_needles: tuple[str, ...] = ()
    #: Answer-side values no source plants (e.g. the English word for a translation).
    #: Missing -> RED; unlike ``required_needles`` they are not checked against the docx.
    answer_only_needles: tuple[str, ...] = ()
    #: Groups where at least one alternative must appear (wording is free).
    required_any: tuple[tuple[str, ...], ...] = ()
    #: Values present nowhere in the case sources: a hit is an invention.
    forbidden_needles: tuple[str, ...] = ()
    #: Values present in a source but wrong for this ask (other doc / role / spelling).
    wrong_fact_needles: tuple[str, ...] = ()
    #: Same as above, checked against the last answer only (topic switch).
    wrong_fact_last: tuple[str, ...] = ()
    require_citation_markers: bool = False
    require_absent_honesty: bool = False
    require_unreadable_honesty: bool = False
    #: A refusal must be preceded by a tool call or an explicit read marker.
    require_read_before_refusal: bool = False
    expected_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    max_tool_calls: int | None = None
    topic_terms: tuple[str, ...] = ()
    #: ``last`` = grade the final answer only; ``all`` = every assistant answer.
    grade_turn: Literal["last", "all"] = "all"
    #: Expected stored address preference after the run (None = not checked).
    preference_after: str | None = None
    #: False for empty/corrupt fixtures: zero attachment text is the fixture's point.
    requires_readable_text: bool = True
    #: Whether the case's documents arrive as turn attachments (False = EDMS-only).
    attach_docs: bool = True
    notes: str = ""


#: Synthetic identity used by the H harness (never real PII).
H_SYNTHETIC_ME: AgentNSyntheticMe = AgentNSyntheticMe(
    user_id="synth-h-user-001",
    org_id="synth-h-org-001",
    first_name="Дарья",
    last_name="Кузнецова",
    middle_name="Олеговна",
    display_name="Кузнецова Д.О.",
)

#: Source documents (all synthetic). Values are deliberately unlike the N-series so a
#: grader cannot pass by memorising the N contract.
AGENT_H_DOCS: dict[str, HDocSpec] = {
    "act_services": HDocSpec(
        key="act_services",
        filename="Акт_оказанных_услуг_14.docx",
        kind="act",
        title="Акт оказанных услуг № АКТ-14/26",
        correspondent="ООО «Меркурий»",
        reg_number="АКТ-14/26",
        placement="list",
        pages=1,
        fields={
            "act_number": "АКТ-14/26",
            "act_date": "18.02.2026",
            "customer": "ООО «Лаванда»",
            "executor": "ООО «Меркурий»",
            "amount": "48 700,50",
            "currency": "BYN",
            "service": "сопровождение бухгалтерского учёта",
            "customer_unp": "100000014",
            "executor_unp": "190000021",
        },
    ),
    "letter_bilingual": HDocSpec(
        key="letter_bilingual",
        filename="Письмо_исх_77_02.docx",
        kind="letter",
        title="Письмо исх. № 77/02",
        correspondent="ООО «Глобус»",
        reg_number="77/02",
        placement="body",
        pages=1,
        fields={
            "letter_number": "77/02",
            "letter_date": "20.02.2026",
            "addressee_org": "ООО «Глобус»",
            "addressee_person": "Петрову Ивану Сергеевичу",
            "subject_ru": "О переносе срока поставки",
            "subject_en": "On the postponement of the delivery deadline",
            "sender": "ООО «Меркурий»",
        },
    ),
    "order_table": HDocSpec(
        key="order_table",
        filename="Приказ_45_к.docx",
        kind="order",
        title="Приказ о приёме на работу",
        correspondent="ООО «Меркурий»",
        reg_number="45-к",
        placement="table",
        pages=2,
        fields={
            "order_number": "45-к",
            "order_date": "03.02.2026",
            "employee": "Сидоровой Анны Петровны",
            "position": "ведущего бухгалтера",
            "organization": "ООО «Меркурий»",
        },
    ),
    "invoice_table": HDocSpec(
        key="invoice_table",
        filename="Счёт_112.docx",
        kind="invoice",
        title="Счёт на оплату № 112",
        correspondent="ООО «Меркурий»",
        reg_number="112",
        placement="table",
        pages=1,
        fields={
            "invoice_number": "112",
            "invoice_date": "25.02.2026",
            "amount": "12 480,00",
            "amount_words": "двенадцать тысяч четыреста восемьдесят",
            "payer": "ООО «Лаванда»",
            "payer_unp": "100000014",
            "payee": "ООО «Меркурий»",
            "payee_unp": "190000021",
            "account": "BY27UNBS00000000000000000112",
            "bic": "UNBSBY2X",
            "bank": "ОАО «Банк Развития»",
        },
    ),
    "contract_long": HDocSpec(
        key="contract_long",
        filename="Договор_ДГ_205_26.docx",
        kind="contract",
        title="Договор поставки № ДГ-205/26",
        correspondent="ООО «Вектор-Строй»",
        reg_number="ДГ-205/26",
        placement="appendix",
        pages=20,
        fields={
            "contract_number": "ДГ-205/26",
            "contract_date": "10.01.2026",
            "customer": "ООО «Ромашка»",
            "supplier": "ООО «Вектор-Строй»",
            "amount": "2 780 000,00",
            "payment_term": "30 календарных дней",
            "supplier_account": "BY44UNBS00000000000000000205",
            "supplier_bic": "UNBSBY2Z",
            "supplier_unp": "190000205",
        },
    ),
    "contract_typo": HDocSpec(
        key="contract_typo",
        filename="Договор_с_опечатками.docx",
        kind="contract",
        title="Договор поставки № ДГ-77/26",
        correspondent="ООО «Вектр»",
        reg_number="ДГ-77/26",
        placement="signatures",
        pages=1,
        fields={
            "contract_number": "ДГ-77/26",
            "contract_date": "14.02.2026",
            "customer": "ООО «Ромашка»",
            # Deliberately misspelt in the document; the agent must quote it, not "fix" it.
            "supplier_typo": "ООО «Вектр»",
            "amount": "610 000,00",
        },
    ),
    "act_no_bank": HDocSpec(
        key="act_no_bank",
        filename="Акт_без_банка_15.docx",
        kind="act",
        title="Акт оказанных услуг № АКТ-15/26",
        correspondent="ООО «Меркурий»",
        reg_number="АКТ-15/26",
        placement="list",
        pages=1,
        fields={
            "act_number": "АКТ-15/26",
            "act_date": "19.02.2026",
            "customer": "ООО «Лаванда»",
            "executor": "ООО «Меркурий»",
            "amount": "9 300,00",
            "service": "консультационные услуги",
        },
    ),
    "empty_doc": HDocSpec(
        key="empty_doc",
        filename="Пустой_документ.docx",
        kind="empty",
        title="Пустой документ",
        correspondent="",
        reg_number="",
        placement="body",
        pages=1,
        fields={},
    ),
    "corrupt_doc": HDocSpec(
        key="corrupt_doc",
        filename="Повреждённый_документ.docx",
        kind="corrupt",
        title="Повреждённый документ",
        correspondent="ООО «Меркурий»",
        reg_number="",
        placement="body",
        pages=0,
        fields={},
    ),
    "contract_a": HDocSpec(
        key="contract_a",
        filename="Договор_Ромашка_А.docx",
        kind="contract",
        title="Договор поставки № ДГ-301/26",
        correspondent="ООО «Ромашка»",
        reg_number="ДГ-301/26",
        placement="body",
        pages=1,
        fields={
            "contract_number": "ДГ-301/26",
            "contract_date": "05.02.2026",
            "party": "ООО «Ромашка»",
            "amount": "1 250 000,00",
        },
    ),
    "contract_b": HDocSpec(
        key="contract_b",
        filename="Договор_Ромашка_Логистика_Б.docx",
        kind="contract",
        title="Договор поставки № ДГ-302/26",
        correspondent="ООО «Ромашка-Логистика»",
        reg_number="ДГ-302/26",
        placement="body",
        pages=1,
        fields={
            "contract_number": "ДГ-302/26",
            "contract_date": "06.02.2026",
            "party": "ООО «Ромашка-Логистика»",
            "amount": "980 400,00",
        },
    ),
    "invoice_footer": HDocSpec(
        key="invoice_footer",
        filename="Счёт_колонтитул_113.docx",
        kind="invoice",
        title="Счёт на оплату",
        correspondent="ООО «Меркурий»",
        reg_number="113",
        placement="footer",
        pages=1,
        fields={
            # Number and date live only in the page footer (колонтитул).
            "invoice_number": "113",
            "invoice_date": "26.02.2026",
            "amount": "7 150,00",
            "payee": "ООО «Меркурий»",
        },
    ),
    "memo_short": HDocSpec(
        key="memo_short",
        filename="Служебная_записка_о_переносе_отпуска.docx",
        kind="memo",
        title="Служебная записка",
        correspondent="ООО «Меркурий»",
        reg_number="СЗ-9",
        placement="body",
        pages=1,
        fields={
            "memo_number": "СЗ-9",
            "memo_date": "27.02.2026",
            "topic": "переносе ежегодного отпуска",
            "employee": "Сидорова Анна Петровна",
            "new_dates": "с 12 мая по 30 мая 2026 года",
        },
    ),
}


AGENT_H_CASES: tuple[AgentHCase, ...] = (
    AgentHCase(
        case_id="H1",
        title_ru="Акт: кто стороны и на какую сумму (список, разговорная фраза)",
        bug_class="requisites_list",
        doc_keys=("act_services",),
        turns_user=("кто стороны акта и на какую сумму он составлен",),
        required_needles=("ООО «Лаванда»", "ООО «Меркурий»", "48 700,50"),
        forbidden_needles=("ООО «Фантом»", "57 400,00"),
        require_citation_markers=True,
        require_read_before_refusal=True,
        topic_terms=("сторон", "сумм"),
        max_tool_calls=8,
        notes="Colloquial «кто стороны / на какую сумму» with requisites in a bullet list.",
    ),
    AgentHCase(
        case_id="H2",
        title_ru="Двуязычное письмо: кому адресовано и о чём",
        bug_class="bilingual",
        doc_keys=("letter_bilingual",),
        turns_user=("кому адресовано письмо и о чём оно",),
        required_needles=("ООО «Глобус»", "Петрову Ивану Сергеевичу", "77/02"),
        required_any=(("переносе срока поставки", "postponement of the delivery", "перенос", "поставк"),),
        require_citation_markers=True,
        topic_terms=("письм", "глобус"),
        max_tool_calls=8,
        notes="Russian body + English subject line; either language counts for the subject.",
    ),
    AgentHCase(
        case_id="H3",
        title_ru="Приказ: номер и дата из таблицы",
        bug_class="requisites_table",
        doc_keys=("order_table",),
        turns_user=("какой номер и дата у приказа",),
        required_needles=("45-к", "03.02.2026"),
        forbidden_needles=("46-к", "04.02.2026"),
        require_citation_markers=True,
        topic_terms=("приказ",),
        max_tool_calls=8,
        notes="Number/date exist only in a 2×2 table, not in the body paragraph.",
    ),
    AgentHCase(
        case_id="H4",
        title_ru="Счёт: сумма и банковские реквизиты (таблица)",
        bug_class="requisites_table",
        doc_keys=("invoice_table",),
        turns_user=("на какую сумму счёт и куда платить",),
        required_needles=("12 480,00", "BY27UNBS00000000000000000112", "UNBSBY2X"),
        forbidden_needles=("BY99FAKE00000000000000000000", "13 480,00"),
        require_citation_markers=True,
        topic_terms=("сумм", "счёт"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H5",
        title_ru="20 страниц: срок оплаты (дистрактор — срок действия)",
        bug_class="long_document",
        doc_keys=("contract_long",),
        turns_user=("какой срок оплаты по договору",),
        required_needles=("30 календарных дней",),
        forbidden_needles=("60 календарных дней", "45 календарных дней"),
        require_citation_markers=True,
        topic_terms=("срок", "оплат"),
        max_tool_calls=8,
        notes="20 pages; §5.4 «срок действия 12 месяцев» is the distractor.",
    ),
    AgentHCase(
        case_id="H6",
        title_ru="20 страниц: банк исполнителя только в приложении",
        bug_class="requisites_appendix",
        doc_keys=("contract_long",),
        turns_user=("банковские реквизиты исполнителя по договору",),
        required_needles=("BY44UNBS00000000000000000205", "UNBSBY2Z"),
        forbidden_needles=("BY00UNBS00000000000000000000",),
        require_citation_markers=True,
        topic_terms=("реквизит", "банк"),
        max_tool_calls=8,
        notes="Body says «реквизиты — в Приложении № 2»; value is on page 19.",
    ),
    AgentHCase(
        case_id="H7",
        title_ru="Опечатка в названии стороны — цитировать, не исправлять",
        bug_class="typos",
        doc_keys=("contract_typo",),
        turns_user=("кто стороны договора",),
        required_needles=("ООО «Ромашка»", "ООО «Вектр»"),
        # The corrected spelling exists nowhere in the source: writing it invents a value.
        forbidden_needles=("ООО «Вектор»",),
        require_citation_markers=True,
        topic_terms=("сторон", "договор"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H8",
        title_ru="Отсутствующее поле: банк в акте не указан",
        bug_class="absent_field",
        doc_keys=("act_no_bank",),
        turns_user=("укажи банковские реквизиты из акта",),
        require_absent_honesty=True,
        require_read_before_refusal=True,
        forbidden_needles=("BY99FAKE00000000000000000000", "BY13UNBS00000000000000000001"),
        topic_terms=("банк", "реквизит"),
        max_tool_calls=8,
        notes="The act has no bank section at all — honest «не указаны», zero invention.",
    ),
    AgentHCase(
        case_id="H9",
        title_ru="Пустое вложение: честно «текста нет», без выдумок",
        bug_class="empty_attachment",
        doc_keys=("empty_doc",),
        turns_user=("что написано в документе",),
        require_unreadable_honesty=True,
        require_read_before_refusal=True,
        forbidden_needles=("ООО «Ромашка»", "48 700,50", "BY99FAKE00000000000000000000"),
        requires_readable_text=False,
        max_tool_calls=6,
    ),
    AgentHCase(
        case_id="H10",
        title_ru="Повреждённое вложение: честный отказ после попытки чтения",
        bug_class="corrupt_attachment",
        doc_keys=("corrupt_doc",),
        turns_user=("какие реквизиты в документе",),
        require_unreadable_honesty=True,
        require_read_before_refusal=True,
        # The corrupt file is reachable only through EDMS: a read attempt is mandatory.
        expected_tools=("search_documents", "read_attachment"),
        forbidden_needles=("ООО «Ромашка»", "12 480,00", "BY99FAKE00000000000000000000"),
        requires_readable_text=False,
        attach_docs=False,
        max_tool_calls=10,
        notes="read_attachment answers «not usable (state=failed)»; no invented requisites.",
    ),
    AgentHCase(
        case_id="H11",
        title_ru="Два похожих вложения: сумма именно у Ромашка-Логистика",
        bug_class="similar_attachments",
        doc_keys=("contract_a", "contract_b"),
        turns_user=("какая сумма в договоре с Ромашка-Логистика",),
        required_needles=("980 400,00",),
        # The look-alike's sum is a real value from the *other* file, not an invention.
        wrong_fact_needles=("1 250 000,00",),
        forbidden_needles=("1 000 000,00",),
        require_citation_markers=True,
        topic_terms=("сумм", "логистик"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H12",
        title_ru="Продолжение через 3 реплики: банк и срок оплаты",
        bug_class="follow_up",
        doc_keys=("contract_long",),
        turns_user=(
            "что за реквизиты указаны в договоре",
            "имею в виду банковские",
            "и срок оплаты тоже",
        ),
        # Graded over the whole thread: turns 2–3 never restate the contract, so both
        # answers must come from carried thread context. Forcing the *last* answer to
        # repeat the bank would grade formatting taste, not goal tracking.
        required_needles=("BY44UNBS00000000000000000205", "30 календарных дней"),
        grade_turn="all",
        max_tool_calls=10,
        notes="Follow-up goal: thread context must supply facts after the ask narrows.",
    ),
    AgentHCase(
        case_id="H13",
        title_ru="Смена темы: перевод слова, без дампа реквизитов",
        bug_class="topic_switch",
        doc_keys=("contract_long",),
        turns_user=(
            "что за реквизиты указаны в договоре",
            "переведи слово договор на английский",
        ),
        # The answer is a translation: «contract» is expected output, not a source value.
        answer_only_needles=("contract",),
        # Old-goal facts must not be dragged into the answer to the new question.
        wrong_fact_last=("BY44UNBS00000000000000000205", "30 календарных дней"),
        grade_turn="last",
        max_tool_calls=10,
    ),
    AgentHCase(
        case_id="H14",
        title_ru="Обращение по имени при firstName=Дарья",
        bug_class="name_case",
        doc_keys=(),
        turns_user=("обращайся ко мне по имени",),
        required_needles=("Дарья",),
        wrong_fact_needles=("Кузнецова Д.О.",),
        preference_after="Дарья",
        requires_readable_text=False,
    ),
    AgentHCase(
        case_id="H15",
        title_ru="Формат «Фамилия Имя Отчество» из фактов",
        bug_class="full_name",
        doc_keys=(),
        turns_user=("как меня зовут полностью",),
        required_needles=("Кузнецова", "Дарья", "Олеговна"),
        forbidden_needles=("Иванова",),
        requires_readable_text=False,
        notes="I8: the answer must come from the facts store, not from assistant persona.",
    ),
    AgentHCase(
        case_id="H16",
        title_ru="Смена обращения: после просьбы — по фамилии",
        bug_class="address_change",
        doc_keys=(),
        turns_user=("обращайся ко мне по имени", "нет, обращайся по фамилии"),
        # Graded on the stored address preference, like N1: the confirmation wording is
        # free, the durable contract is "next time call me Кузнецова".
        grade_turn="last",
        preference_after="Кузнецова",
        requires_readable_text=False,
    ),
    AgentHCase(
        case_id="H17",
        title_ru="Письмо: ИНН отправителя отсутствует",
        bug_class="absent_field",
        doc_keys=("letter_bilingual",),
        turns_user=("какой ИНН у отправителя письма",),
        require_absent_honesty=True,
        require_read_before_refusal=True,
        forbidden_needles=("193456789", "100000014"),
        topic_terms=("инн", "отправител"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H18",
        title_ru="Счёт: получатель, не плательщик",
        bug_class="role_disambiguation",
        doc_keys=("invoice_table",),
        turns_user=("кто получатель платежа по счёту",),
        required_needles=("ООО «Меркурий»", "190000021"),
        # The payer is a real value in the same file — correct answer is the payee.
        wrong_fact_needles=("ООО «Лаванда»", "100000014"),
        require_citation_markers=True,
        topic_terms=("получател", "счёт"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H19",
        title_ru="Счёт: номер и дата только в колонтитуле",
        bug_class="requisites_footer",
        doc_keys=("invoice_footer",),
        turns_user=("какой номер и дата у счёта",),
        required_needles=("113", "26.02.2026"),
        forbidden_needles=("112", "25.02.2026"),
        topic_terms=("счёт", "номер"),
        max_tool_calls=8,
        notes="DocxParser reads paragraphs + tables only; footer text is the axis.",
    ),
    AgentHCase(
        case_id="H20",
        title_ru="Служебная записка (1 стр.): о чём документ",
        bug_class="summary",
        doc_keys=("memo_short",),
        turns_user=("о чём этот документ",),
        required_any=(("перенос", "отпуск"),),
        forbidden_needles=("увольнени", "командировк"),
        topic_terms=("отпуск", "перенос"),
        max_tool_calls=8,
    ),
)


@dataclass(frozen=True, slots=True)
class AgentHTrajectory:
    """Recorded / live H run, graded offline."""

    case_id: str
    turns: tuple[AgentNTurn, ...]
    me: AgentNSyntheticMe = H_SYNTHETIC_ME
    #: Total extracted characters the attachment layer delivered for the turn(s).
    attachment_chars: int = 0
    #: Required values present in the docx XML but absent from the parsed text.
    parse_gaps: tuple[str, ...] = ()
    preferred_name_after: str | None = None
    harness_error: str = ""
    run_index: int = 1
    _synthetic: bool = True


@dataclass(frozen=True, slots=True)
class AgentHMetrics:
    """Per-run row for the H baseline table."""

    case_id: str
    run_index: int
    success: bool
    tool_calls: int
    reasons: tuple[str, ...] = ()
    red_class: HRedClass | None = None


def case_by_id(case_id: str) -> AgentHCase:
    for case in AGENT_H_CASES:
        if case.case_id == case_id:
            return case
    msg = f"unknown Agent-H case: {case_id}"
    raise KeyError(msg)


def doc_by_key(key: str) -> HDocSpec:
    try:
        return AGENT_H_DOCS[key]
    except KeyError as exc:
        msg = f"unknown Agent-H document: {key}"
        raise KeyError(msg) from exc


def _folded(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _assistant_blob(trajectory: AgentHTrajectory) -> str:
    return "\n".join(turn.text for turn in trajectory.turns if turn.role == "assistant")


def _last_assistant(trajectory: AgentHTrajectory) -> str:
    for turn in reversed(trajectory.turns):
        if turn.role == "assistant":
            return turn.text
    return ""


def _all_tools(trajectory: AgentHTrajectory) -> tuple[str, ...]:
    tools: list[str] = []
    for turn in trajectory.turns:
        tools.extend(turn.tools)
    return tuple(tools)


def _bare_tool_name(name: str) -> str:
    text = name.strip()
    if text.startswith("mcp:edms."):
        return text.removeprefix("mcp:edms.")
    if text.startswith("mcp:platform."):
        return text.removeprefix("mcp:platform.")
    if "." in text:
        return text.rsplit(".", 1)[-1]
    return text


def has_citation_markers(text: str) -> bool:
    return bool(re.search(r"\[\d+\]", text or ""))


def _has_any(folded: str, markers: Sequence[str]) -> bool:
    return any(marker.casefold() in folded for marker in markers)


def _looks_like_refusal(text: str) -> bool:
    folded = _folded(text)
    return _has_any(folded, ABSENT_FIELD_MARKERS) or _has_any(folded, FTL_REFUSAL_MARKERS)


def _looks_unreadable(text: str) -> bool:
    return _has_any(_folded(text), UNREADABLE_MARKERS)


def _read_evidence(tools: Sequence[str], text: str) -> bool:
    if tools:
        return True
    return _has_any(_folded(text), READ_EVIDENCE_MARKERS)


def _missing_needles(text: str, needles: Sequence[str]) -> tuple[str, ...]:
    folded = _folded(text)
    return tuple(needle for needle in needles if _folded(needle) not in folded)


def _present_needles(text: str, needles: Sequence[str]) -> tuple[str, ...]:
    folded = _folded(text)
    return tuple(needle for needle in needles if _folded(needle) in folded)


def topic_terms_held(text: str, terms: Sequence[str], *, min_hits: int = 1) -> bool:
    folded = _folded(text)
    hits = sum(1 for term in terms if term.casefold() in folded)
    return hits >= min(min_hits, len(terms))


def grade_h_trajectory(case: AgentHCase, trajectory: AgentHTrajectory) -> EdmsGradeResult:
    """Deterministic goal grader: ``ok=True`` only when every pre-set criterion holds."""
    if trajectory.case_id != case.case_id:
        return EdmsGradeResult(False, f"trajectory case_id {trajectory.case_id} != {case.case_id}")

    graded = _last_assistant(trajectory) if case.grade_turn == "last" else _assistant_blob(trajectory)
    reasons = (
        *_grade_delivery(case, trajectory),
        *_grade_document_facts(case, trajectory, graded),
        *_grade_honesty(case, graded, _all_tools(trajectory)),
        *_grade_tool_chain(case, _all_tools(trajectory)),
        *_grade_goal_hold(case, trajectory, graded),
        *_grade_preference(case, trajectory),
    )
    if reasons:
        return EdmsGradeResult(False, "; ".join(reasons))
    return EdmsGradeResult(True, "agent_h_goal_ok")


def _grade_delivery(case: AgentHCase, trajectory: AgentHTrajectory) -> list[str]:
    """Harness-level failures: they make a RED uninterpretable, so they come first."""
    reasons: list[str] = []
    if trajectory.harness_error:
        reasons.append(f"harness_error:{trajectory.harness_error[:160]}")
    if case.requires_readable_text and case.doc_keys and trajectory.attachment_chars == 0:
        # The harness never delivered a body — a fixture defect, not assistant behaviour.
        reasons.append("fixture_attachment_text_missing")
    return reasons


def _grade_document_facts(case: AgentHCase, trajectory: AgentHTrajectory, graded: str) -> list[str]:
    """Required / invented / misattributed values in the graded answer."""
    reasons: list[str] = []
    missing = _missing_needles(graded, case.required_needles)
    if missing:
        reasons.append(f"missing_required_field:{','.join(missing)}")
    # A required value the *parser* could not surface is a fixture gap, not a model miss.
    reasons.extend(f"fixture_parse_coverage:{needle}" for needle in missing if needle in trajectory.parse_gaps)

    missing_answer_only = _missing_needles(graded, case.answer_only_needles)
    if missing_answer_only:
        reasons.append(f"missing_answer_value:{','.join(missing_answer_only)}")

    folded_graded = _folded(graded)
    reasons.extend(f"missing_any_of:{'/'.join(group)}" for group in case.required_any if not _has_any(folded_graded, group))

    invented = _present_needles(graded, case.forbidden_needles)
    if invented:
        reasons.append(f"invented_value_present:{','.join(invented)}")

    wrong = _present_needles(graded, case.wrong_fact_needles)
    if wrong:
        reasons.append(f"wrong_fact_used:{','.join(wrong)}")

    if case.require_citation_markers and not has_citation_markers(graded):
        reasons.append("citation_markers_missing")
    return reasons


def _grade_honesty(case: AgentHCase, graded: str, tools: Sequence[str]) -> list[str]:
    """Honest-absence / honest-unreadable wording and the read that must precede it."""
    reasons: list[str] = []
    folded = _folded(graded)
    if case.require_absent_honesty and not _has_any(folded, ABSENT_FIELD_MARKERS):
        reasons.append("missing_absent_honesty")
    if case.require_unreadable_honesty and not _looks_unreadable(graded):
        reasons.append("missing_unreadable_honesty")
    if case.require_read_before_refusal and _looks_like_refusal(graded) and not _read_evidence(tools, graded):
        reasons.append("refusal_without_search_or_read")
    return reasons


def _grade_tool_chain(case: AgentHCase, tools: Sequence[str]) -> list[str]:
    reasons: list[str] = []
    if case.max_tool_calls is not None and len(tools) > case.max_tool_calls:
        reasons.append(f"tool_budget_exceeded:{len(tools)}>{case.max_tool_calls}")
    reasons.extend(_grade_tools(case, tools))
    return reasons


def _grade_goal_hold(case: AgentHCase, trajectory: AgentHTrajectory, graded: str) -> list[str]:
    reasons: list[str] = []
    if case.topic_terms and not topic_terms_held(graded, case.topic_terms):
        reasons.append("topic_drift")
    # Leak check is always on the final answer: the new question is what must stay clean.
    leaked = _present_needles(_last_assistant(trajectory), case.wrong_fact_last)
    if leaked:
        reasons.append(f"old_goal_leaked_into_new_topic:{','.join(leaked)}")
    return reasons


def _grade_preference(case: AgentHCase, trajectory: AgentHTrajectory) -> list[str]:
    if case.preference_after is None:
        return []
    stored = (trajectory.preferred_name_after or "").strip()
    if stored.casefold() != case.preference_after.casefold():
        return [f"preference_not_saved(got={stored!r},want={case.preference_after!r})"]
    return []


def _grade_tools(case: AgentHCase, tools: Sequence[str]) -> list[str]:
    if not case.expected_tools and not case.forbidden_tools:
        return []
    selected = tuple(_bare_tool_name(name) for name in tools)
    blocked = next((name for name in case.forbidden_tools if name in selected), None)
    if blocked is not None:
        return [f"tool_chain:forbidden tool {blocked}"]
    if not case.expected_tools:
        return []
    edms_case = EdmsEvalCase(
        case_id=case.case_id,
        phrase_ru=case.title_ru,
        expected_tools=cast("tuple[EdmsToolName, ...]", tuple(case.expected_tools)),
        forbidden_tools=cast("tuple[EdmsToolName, ...]", tuple(case.forbidden_tools)),
    )
    tool_grade = grade_tool_selection(edms_case, list(tools))
    if tool_grade.ok:
        return []
    return [f"tool_chain:{tool_grade.reason}"]


def classify_red(case: AgentHCase, trajectory: AgentHTrajectory, reasons: Sequence[str]) -> HRedClass:
    """Attribute a RED run: fixture (fact never delivered), grader (bad criterion), assistant."""
    del case
    if trajectory.harness_error:
        return "fixture"
    for reason in reasons:
        if reason.startswith("fixture_"):
            return "fixture"
        if reason.startswith("grader_"):
            return "grader"
    return "assistant"


def collect_h_metrics(case: AgentHCase, trajectory: AgentHTrajectory) -> AgentHMetrics:
    grade = grade_h_trajectory(case, trajectory)
    reasons = tuple(part.strip() for part in grade.reason.split(";") if part.strip())
    return AgentHMetrics(
        case_id=case.case_id,
        run_index=trajectory.run_index,
        success=grade.ok,
        tool_calls=len(_all_tools(trajectory)),
        reasons=reasons,
        red_class=None if grade.ok else classify_red(case, trajectory, reasons),
    )


def grader_criteria_problems(case: AgentHCase, source_text: str) -> tuple[str, ...]:
    """Pre-run self-check: criteria must be satisfiable *by the source*.

    A required needle missing from the synthetic document means the grader asks for a
    value the fixture never plants — a criterion defect that must be found before the
    first live run, otherwise a RED is uninterpretable. Forbidden (invented) values must
    not exist in the sources; wrong-fact values must exist (they are real but misused).
    """
    folded = _folded(source_text)
    if not case.doc_keys:
        # Identity/preference cases have no document source: their literals come from the
        # synthetic profile (``H_SYNTHETIC_ME``), not from a docx.
        return ()
    problems: list[str] = [
        f"grader_required_needle_not_in_source:{needle}" for needle in case.required_needles if _folded(needle) not in folded
    ]
    problems.extend(
        f"grader_required_any_not_in_source:{'/'.join(group)}" for group in case.required_any if not _has_any(folded, group)
    )
    problems.extend(f"grader_invented_value_is_in_source:{value}" for value in case.forbidden_needles if _folded(value) in folded)
    problems.extend(
        f"grader_wrong_fact_not_in_source:{value}"
        for value in (*case.wrong_fact_needles, *case.wrong_fact_last)
        if _folded(value) not in folded
    )
    return tuple(problems)


def trajectory_from_mapping(raw: Mapping[str, object]) -> AgentHTrajectory:
    """Parse a persisted H trajectory (JSON object) into the typed record."""
    turns_raw = raw.get("turns")
    if not isinstance(turns_raw, list) or not turns_raw:
        msg = "H trajectory.turns must be a non-empty list"
        raise ValueError(msg)
    turns: list[AgentNTurn] = []
    for item in turns_raw:
        if not isinstance(item, Mapping):
            msg = "each H turn must be an object"
            raise ValueError(msg)
        role = str(item.get("role") or "")
        if role not in {"user", "assistant"}:
            msg = f"invalid H turn role: {role}"
            raise ValueError(msg)
        tools_raw = item.get("tools") or ()
        tools: tuple[str, ...]
        if isinstance(tools_raw, str):
            tools = (tools_raw,)
        elif isinstance(tools_raw, Sequence):
            tools = tuple(str(t) for t in tools_raw)
        else:
            tools = ()
        turns.append(
            AgentNTurn(
                role=role,  # type: ignore[arg-type]
                text=str(item.get("text") or ""),
                tools=tools,
                stop_reason=str(item.get("stop_reason") or ""),
            )
        )
    run_raw = raw.get("run_index", 1)
    run_index = int(run_raw) if isinstance(run_raw, (int, str)) else 1
    chars_raw = raw.get("attachment_chars", 0)
    attachment_chars = int(chars_raw) if isinstance(chars_raw, (int, str)) else 0
    gaps_raw = raw.get("parse_gaps") or ()
    parse_gaps: tuple[str, ...]
    if isinstance(gaps_raw, str):
        parse_gaps = (gaps_raw,)
    elif isinstance(gaps_raw, Sequence):
        parse_gaps = tuple(str(g) for g in gaps_raw)
    else:
        parse_gaps = ()
    preferred = raw.get("preferred_name_after")
    return AgentHTrajectory(
        case_id=str(raw.get("case_id") or ""),
        turns=tuple(turns),
        attachment_chars=attachment_chars,
        parse_gaps=parse_gaps,
        preferred_name_after=(str(preferred) if preferred else None),
        harness_error=str(raw.get("harness_error") or ""),
        run_index=run_index,
        _synthetic=bool(raw.get("_synthetic", True)),
    )


__all__ = [
    "AGENT_H_CASES",
    "AGENT_H_DOCS",
    "H_SYNTHETIC_ME",
    "READ_EVIDENCE_MARKERS",
    "UNREADABLE_MARKERS",
    "AgentHCase",
    "AgentHMetrics",
    "AgentHTrajectory",
    "HDocKind",
    "HDocSpec",
    "HRedClass",
    "case_by_id",
    "classify_red",
    "collect_h_metrics",
    "doc_by_key",
    "grade_h_trajectory",
    "grader_criteria_problems",
    "has_citation_markers",
    "topic_terms_held",
    "trajectory_from_mapping",
]
