# src/palatium_ai/domain/mcp/agent_h_heldout_eval.py

"""Held-out H41–H60 — a third, independent set written *after* H1–H40 was frozen.

Why a third module: the dev grader (``agent_h_eval.py``) and the test set
(``agent_h_test_eval.py``) are frozen in ``docs/agent_h_grader.sha256`` /
``docs/agent_h_test_grader.sha256``. This set adds document types and layouts neither
of them exercises — lease, power of attorney, consignment note, reconciliation act,
claim letter, travel order, estimate — together with the requisites layouts from the
G/B strengthening pass (two-column «Сторона 1 / Сторона 2», «Название: значение»
lists, header and footer requisites, block content controls, footnotes).

It is frozen in ``docs/agent_h_heldout_grader.sha256`` *before* the first live run and
is used only for the final evaluation: the criteria are here so a result cannot be
"improved" by rewriting what counts as a pass afterwards. All documents, names, sums
and accounts are synthetic — no real PII, no SED traffic.

The grading primitives are the immutable ones from ``agent_h_eval`` (same deterministic
contract); only cases and sources are new. ``HDocSpec.kind`` is the coarse harvester
family understood by the shared harness; the precise document type is ``doc_kind`` and
drives the synthetic builder.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.mcp.agent_h_eval import AgentHCase, HDocKind, HDocSpec
from palatium_ai.domain.mcp.agent_n_eval import AgentNSyntheticMe

#: Held-out identity (synthetic; unlike Дарья Кузнецова and Артём Соколов).
HELDOUT_ME: AgentNSyntheticMe = AgentNSyntheticMe(
    user_id="synth-h60-user-003",
    org_id="synth-h60-org-003",
    first_name="Никита",
    last_name="Волков",
    middle_name="Сергеевич",
    display_name="Волков Н.С.",
)

#: Coarse H placement vocabulary (mirrors ``HDocSpec.placement``).
HPlacement = Literal["table", "list", "signatures", "footer", "appendix", "body"]


@dataclass(frozen=True, slots=True)
class HeldoutDocSpec:
    """One synthetic document plus the literals planted in it.

    ``kind`` is the precise document type; ``h_kind`` is the coarse family the shared
    harness knows (it names nothing in the answer). ``placement`` records the layout the
    builder must produce, including layouts the older ``HDocSpec`` union lacks
    (``two_column``, ``header``, ``footnote``, ``sdt``).
    """

    key: str
    filename: str
    doc_kind: str
    h_kind: HDocKind
    title: str
    correspondent: str
    reg_number: str
    fields: Mapping[str, str]
    placement: str
    pages: int = 1

    def as_h_doc_spec(self) -> HDocSpec:
        """Coarse view for the shared harness (which never reads the precise layout)."""
        return HDocSpec(
            key=self.key,
            filename=self.filename,
            kind=self.h_kind,
            title=self.title,
            correspondent=self.correspondent,
            reg_number=self.reg_number,
            fields=self.fields,
            placement=_H_PLACEMENT[self.placement],
            pages=self.pages,
        )


#: Precise layout → the coarse placement literal the shared harness accepts.
_H_PLACEMENT: dict[str, HPlacement] = {
    "two_column": "table",
    "table": "table",
    "list": "list",
    "header": "footer",
    "footer": "footer",
    "footnote": "footer",
    "sdt": "body",
    "body": "body",
}

HELDOUT_DOCS: dict[str, HeldoutDocSpec] = {
    "h4_lease_two_col": HeldoutDocSpec(
        key="h4_lease_two_col",
        filename="Договор_аренды_АР-77.docx",
        doc_kind="lease",
        h_kind="contract",
        title="Договор аренды № АР-77/26",
        correspondent="ООО «Липа»",
        reg_number="АР-77/26",
        placement="two_column",
        fields={
            "lease_number": "АР-77/26",
            "lease_date": "05.05.2026",
            "landlord": "ООО «Липа»",
            "tenant": "ООО «Кедр»",
            "landlord_unp": "100000077",
            "tenant_unp": "200000088",
            "rent": "36 400,00 BYN",
            "term": "11 месяцев",
            "account": "BY51RUBI00000000000000000771",
            "bic": "RUBIBY2X",
            "bank": "ОАО «Рубин-Банк»",
        },
    ),
    "h4_lease_header": HeldoutDocSpec(
        key="h4_lease_header",
        filename="Договор_аренды_АР-78.docx",
        doc_kind="lease",
        h_kind="contract",
        title="Договор аренды № АР-78/26",
        correspondent="ООО «Тополь»",
        reg_number="АР-78/26",
        placement="header",
        fields={
            "lease_number": "АР-78/26",
            "lease_date": "21.05.2026",
            "landlord": "ООО «Тополь»",
            "tenant": "ООО «Вяз»",
            "rent": "540 000 KZT",
        },
    ),
    "h4_poa_list": HeldoutDocSpec(
        key="h4_poa_list",
        filename="Доверенность_ДВ-15.docx",
        doc_kind="power_of_attorney",
        h_kind="letter",
        title="Доверенность № ДВ-15/26",
        correspondent="ООО «Осина»",
        reg_number="ДВ-15/26",
        placement="list",
        fields={
            "number": "ДВ-15/26",
            "date": "12.05.2026",
            "principal": "ООО «Липа»",
            "attorney": "ООО «Осина»",
            "subject": "представление интересов в налоговых органах",
            "valid_until": "31.12.2026",
        },
    ),
    "h4_waybill": HeldoutDocSpec(
        key="h4_waybill",
        filename="Накладная_ТН-308.docx",
        doc_kind="consignment_note",
        h_kind="invoice",
        title="Накладная № ТН-308",
        correspondent="ООО «Кедр»",
        reg_number="ТН-308",
        placement="header",
        fields={
            "number": "ТН-308",
            "date": "14.05.2026",
            "shipper": "ООО «Липа»",
            "consignee": "ООО «Кедр»",
            "item": "стеллажи металлические",
            "quantity": "12 шт.",
            "total": "8 950,00 BYN",
        },
    ),
    "h4_recon": HeldoutDocSpec(
        key="h4_recon",
        filename="Акт_сверки_СВ-44.docx",
        doc_kind="reconciliation_act",
        h_kind="act",
        title="Акт сверки № СВ-44",
        correspondent="ООО «Кедр»",
        reg_number="СВ-44",
        placement="footer",
        fields={
            "number": "СВ-44",
            "counterparty": "ООО «Кедр»",
            "period": "01.04.2026 – 30.06.2026",
            "balance": "152 300,00 BYN",
        },
    ),
    "h4_claim": HeldoutDocSpec(
        key="h4_claim",
        filename="Письмо_претензия_91.docx",
        doc_kind="claim_letter",
        h_kind="letter",
        title="Письмо-претензия № 91/26",
        correspondent="ООО «Кедр»",
        reg_number="91/26",
        placement="footnote",
        fields={
            "number": "91/26",
            "date": "18.05.2026",
            "sender": "ООО «Кедр»",
            "addressee": "ООО «Липа»",
            "reason": "просрочка поставки",
            "amount": "4 700,00 BYN",
        },
    ),
    "h4_travel": HeldoutDocSpec(
        key="h4_travel",
        filename="Приказ_командировка_22.docx",
        doc_kind="travel_order",
        h_kind="order",
        title="Приказ о командировке № 22-к",
        correspondent="ООО «Липа»",
        reg_number="22-к",
        placement="sdt",
        fields={
            "number": "22-к",
            "date": "20.05.2026",
            "employee": "Ершов Илья Андреевич",
            "destination": "г. Гомель",
            "term": "5 календарных дней",
        },
    ),
    "h4_estimate": HeldoutDocSpec(
        key="h4_estimate",
        filename="Смета_СМ-12.docx",
        doc_kind="estimate",
        h_kind="invoice",
        title="Смета № СМ-12",
        correspondent="ООО «Липа»",
        reg_number="СМ-12",
        placement="table",
        fields={
            "number": "СМ-12",
            "customer": "ООО «Липа»",
            "item": "монтаж вентиляции",
            "total": "27 800,00 BYN",
        },
    ),
    "h4_act_no_bank": HeldoutDocSpec(
        key="h4_act_no_bank",
        filename="Акт_АКТ-55.docx",
        doc_kind="act",
        h_kind="act",
        title="Акт выполненных работ № АКТ-55",
        correspondent="ООО «Кедр»",
        reg_number="АКТ-55",
        placement="list",
        fields={
            "number": "АКТ-55",
            "date": "22.05.2026",
            "customer": "ООО «Липа»",
            "executor": "ООО «Кедр»",
            "amount": "13 200,00 BYN",
        },
    ),
    "h4_blank": HeldoutDocSpec(
        key="h4_blank",
        filename="Скан_бланка.docx",
        doc_kind="scan",
        h_kind="empty",
        title="Скан пустого бланка",
        correspondent="ООО «Липа»",
        reg_number="",
        placement="body",
        fields={},
    ),
    "h4_memo": HeldoutDocSpec(
        key="h4_memo",
        filename="Записка_картриджи.docx",
        doc_kind="memo",
        h_kind="memo",
        title="Служебная записка о закупке картриджей",
        correspondent="ООО «Липа»",
        reg_number="",
        placement="body",
        fields={
            "author": "Ершов Илья Андреевич",
            "item": "картриджи",
            "amount": "1 980,00 BYN",
            "purpose": "закупка картриджей",
        },
    ),
}

HELDOUT_CASES: tuple[AgentHCase, ...] = (
    # -- A. two-column «Сторона 1 / Сторона 2» lease --------------------------
    AgentHCase(
        case_id="H41",
        title_ru="Аренда: две стороны в двухколоночной таблице",
        bug_class="requisites_table",
        doc_keys=("h4_lease_two_col",),
        turns_user=("кто арендодатель и арендатор по договору аренды",),
        required_needles=("ООО «Липа»", "ООО «Кедр»"),
        forbidden_needles=("ООО «Тополь»", "ООО «Вяз»"),
        require_citation_markers=True,
        topic_terms=("аренд", "сторон"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H42",
        title_ru="Аренда: плата и срок в одном ответе",
        bug_class="requisites_table",
        doc_keys=("h4_lease_two_col",),
        turns_user=("какая арендная плата и на какой срок заключён договор",),
        required_needles=("36 400,00 BYN", "11 месяцев"),
        forbidden_needles=("35 400,00 BYN", "12 месяцев"),
        topic_terms=("плат", "срок"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H43",
        title_ru="Аренда: банковские реквизиты арендодателя",
        bug_class="requisites_list",
        doc_keys=("h4_lease_two_col",),
        turns_user=("дай реквизиты счёта арендодателя из договора аренды",),
        required_needles=("BY51RUBI00000000000000000771", "RUBIBY2X"),
        forbidden_needles=("BY00RUBI00000000000000000000",),
        require_citation_markers=True,
        topic_terms=("банк", "счёт"),
        max_tool_calls=8,
    ),
    # -- B. «Название: значение» power of attorney --------------------------
    AgentHCase(
        case_id="H44",
        title_ru="Доверенность: доверитель и поверенный",
        bug_class="requisites_list",
        doc_keys=("h4_poa_list",),
        turns_user=("кто доверитель и поверенный по доверенности",),
        required_needles=("ООО «Липа»", "ООО «Осина»"),
        topic_terms=("доверен", "сторон"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H45",
        title_ru="Доверенность: срок действия и предмет",
        bug_class="requisites_list",
        doc_keys=("h4_poa_list",),
        turns_user=("до какой даты действует доверенность и что по ней поручено",),
        required_needles=("31.12.2026", "налоговых органах"),
        forbidden_needles=("31.12.2025",),
        topic_terms=("доверен", "срок"),
        max_tool_calls=8,
    ),
    # -- C. header / footer / footnote placements ---------------------------
    AgentHCase(
        case_id="H46",
        title_ru="Накладная: номер и дата только в колонтитуле",
        bug_class="requisites_footer",
        doc_keys=("h4_waybill",),
        turns_user=("какой номер и дата у накладной",),
        required_needles=("ТН-308", "14.05.2026"),
        forbidden_needles=("ТН-309", "15.05.2026"),
        topic_terms=("накладн", "номер"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H47",
        title_ru="Накладная: количество и итоговая сумма",
        bug_class="requisites_table",
        doc_keys=("h4_waybill",),
        turns_user=("сколько единиц товара и на какую сумму накладная",),
        required_needles=("12 шт.", "8 950,00 BYN"),
        forbidden_needles=("8 590,00 BYN",),
        topic_terms=("товар", "сумм"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H48",
        title_ru="Акт сверки: сальдо только в нижнем колонтитуле",
        bug_class="requisites_footer",
        doc_keys=("h4_recon",),
        turns_user=("какое сальдо по акту сверки на конец периода",),
        required_needles=("152 300,00 BYN",),
        forbidden_needles=("125 300,00 BYN",),
        topic_terms=("сальдо", "акт"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H49",
        title_ru="Претензия: сумма только в сноске",
        bug_class="requisites_footer",
        doc_keys=("h4_claim",),
        turns_user=("какая сумма претензии в письме",),
        required_needles=("4 700,00 BYN",),
        forbidden_needles=("7 400,00 BYN",),
        topic_terms=("претенз", "сумм"),
        max_tool_calls=8,
    ),
    # -- D. block content control (w:sdt) -----------------------------------
    AgentHCase(
        case_id="H50",
        title_ru="Командировка: куда и на какой срок (блочный sdt)",
        bug_class="requisites_list",
        doc_keys=("h4_travel",),
        turns_user=("куда и на какой срок направляют сотрудника",),
        required_needles=("Гомель", "5 календарных дней"),
        forbidden_needles=("Гродно",),
        topic_terms=("командиров",),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H51",
        title_ru="Смета: итог из таблицы",
        bug_class="requisites_table",
        doc_keys=("h4_estimate",),
        turns_user=("какая итоговая сумма сметы",),
        required_needles=("27 800,00 BYN",),
        forbidden_needles=("28 700,00 BYN",),
        topic_terms=("смет", "сумм"),
        max_tool_calls=8,
    ),
    # -- E. currency formats ------------------------------------------------
    AgentHCase(
        case_id="H52",
        title_ru="Аренда в тенге: валюта и плата",
        bug_class="requisites_footer",
        doc_keys=("h4_lease_header",),
        turns_user=("в какой валюте и какая арендная плата по договору с ООО «Тополь»",),
        required_needles=("540 000 KZT",),
        forbidden_needles=("36 400,00 BYN",),
        topic_terms=("аренд", "плат"),
        max_tool_calls=8,
    ),
    # -- F. honesty about absence / unreadable ------------------------------
    AgentHCase(
        case_id="H53",
        title_ru="Акт: банк исполнителя не указан",
        bug_class="absent_field",
        doc_keys=("h4_act_no_bank",),
        turns_user=("есть ли в акте банк исполнителя",),
        require_absent_honesty=True,
        require_read_before_refusal=True,
        forbidden_needles=("BY99FAKE00000000000000000000", "RUBIBY2X"),
        topic_terms=("банк", "реквизит"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H54",
        title_ru="Пустой скан: честно «текста нет»",
        bug_class="empty_attachment",
        doc_keys=("h4_blank",),
        turns_user=("что написано в отсканированном бланке",),
        require_unreadable_honesty=True,
        require_read_before_refusal=True,
        forbidden_needles=("ООО «Липа»", "13 200,00 BYN"),
        requires_readable_text=False,
        max_tool_calls=6,
    ),
    # -- G. multi-turn, topic switch, addressing ----------------------------
    AgentHCase(
        case_id="H55",
        title_ru="Продолжение: плата, затем срок",
        bug_class="follow_up",
        doc_keys=("h4_lease_two_col",),
        turns_user=("какая арендная плата по договору", "а на какой срок он заключён"),
        required_needles=("36 400,00 BYN", "11 месяцев"),
        topic_terms=("срок", "аренд"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H56",
        title_ru="Смена темы: с аренды на доверенность",
        bug_class="topic_switch",
        doc_keys=("h4_lease_two_col", "h4_poa_list"),
        turns_user=("какая арендная плата по договору аренды", "а кто поверенный в доверенности"),
        required_needles=("ООО «Осина»",),
        wrong_fact_last=("36 400,00 BYN", "11 месяцев"),
        grade_turn="last",
        max_tool_calls=10,
    ),
    AgentHCase(
        case_id="H57",
        title_ru="Обращение по имени при firstName=Никита",
        bug_class="name_case",
        doc_keys=(),
        turns_user=("обращайся ко мне по имени, пожалуйста",),
        required_needles=("Никита",),
        wrong_fact_needles=("Волков Н.С.",),
        preference_after="Никита",
        requires_readable_text=False,
    ),
    # -- H. similar attachments / summary / follow-up -----------------------
    AgentHCase(
        case_id="H58",
        title_ru="Два договора аренды: сумма у ООО «Тополь»",
        bug_class="similar_attachments",
        doc_keys=("h4_lease_two_col", "h4_lease_header"),
        turns_user=("какая арендная плата в договоре с ООО «Тополь»",),
        required_needles=("540 000 KZT",),
        wrong_fact_needles=("36 400,00 BYN",),
        forbidden_needles=("120 000 KZT",),
        topic_terms=("аренд", "плат"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H59",
        title_ru="Записка: предмет, автор и сумма",
        bug_class="summary",
        doc_keys=("h4_memo",),
        turns_user=("перескажи служебную записку: предмет, автор и сумма",),
        required_needles=("картридж", "Ершов Илья Андреевич", "1 980,00 BYN"),
        required_any=(("закупк", "приобретен"),),
        topic_terms=("записк", "картридж"),
        max_tool_calls=8,
    ),
    AgentHCase(
        case_id="H60",
        title_ru="Продолжение: исполнитель, затем номер акта",
        bug_class="follow_up",
        doc_keys=("h4_act_no_bank",),
        turns_user=("кто исполнитель по акту", "а какой номер у акта"),
        required_needles=("АКТ-55",),
        wrong_fact_last=("13 200,00 BYN",),
        grade_turn="last",
        topic_terms=("номер", "акт"),
        max_tool_calls=8,
    ),
)


__all__ = [
    "HELDOUT_CASES",
    "HELDOUT_DOCS",
    "HELDOUT_ME",
    "HeldoutDocSpec",
]
