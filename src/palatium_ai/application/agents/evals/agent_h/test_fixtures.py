# src/palatium_ai/application/agents/evals/agent_h/test_fixtures.py

"""Synthetic ``.docx`` sources for the held-out H21–H40 test set.

Same discipline as the dev fixtures: documents are written with python-docx and read
back through the production ``DocxParser``, every literal the grader expects is planted
from the spec's field map, and the footer probe (H39) keeps number/date only in the page
footer so a RED is classed ``fixture`` until the parser reads it.

Kept in its own module so the dev harness (``fixtures.py``) stays untouched while the
test set is measured.
"""

from __future__ import annotations

import io

from pathlib import Path
from typing import TYPE_CHECKING, Any

from palatium_ai.application.agents.evals.agent_h.fixtures import H_CORRUPT_BYTES, raw_docx_text
from palatium_ai.domain.mcp.agent_h_eval import AgentHCase, HDocSpec
from palatium_ai.domain.mcp.agent_h_test_eval import AGENT_H_TEST_CASES, AGENT_H_TEST_DOCS

if TYPE_CHECKING:
    from collections.abc import Iterable

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PARSE_MAX_CHARS = 200_000

#: ``test_fixtures.py`` → agent_h → evals → agents → application → palatium_ai → src → <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[6]
H_TEST_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "agent_h_test"
H_TEST_DOCS_DIR = H_TEST_FIXTURES_ROOT / "docs"


def _document() -> Any:
    from docx import Document

    doc: Any = Document()
    return doc


def _para(doc: Any, text: str, *, style: str | None = None) -> Any:
    return doc.add_paragraph(text, style=style) if style else doc.add_paragraph(text)


def _table(doc: Any, rows: list[list[str]]) -> Any:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for row_index, values in enumerate(rows):
        for col_index, value in enumerate(values):
            table.cell(row_index, col_index).text = value
    return table


def _signatures(doc: Any, left: str, right: str) -> None:
    _para(doc, "")
    _para(doc, f"Заказчик: {left} ______________________ / ________________")
    _para(doc, f"Исполнитель: {right} ______________________ / ________________")
    _para(doc, "М.П.")


def _build_act(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, "г. Минск")
    _para(doc, f"Дата составления: {f['act_date']}")
    _para(doc, f"Номер акта: {f['act_number']}")
    _para(doc, "Стороны:")
    _para(doc, f"Заказчик — {f['customer']}, УНП {f['customer_unp']}", style="List Bullet")
    _para(doc, f"Исполнитель — {f['executor']}, УНП {f['executor_unp']}", style="List Bullet")
    _para(doc, f"Выполненные работы: {f['work']}.")
    _para(doc, f"Стоимость работ: {f['amount']} {f['currency']}.")
    _para(doc, "Работы выполнены в полном объёме, претензий по качеству нет.")
    _signatures(doc, f["customer"], f["executor"])
    return doc


def _build_letter(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"Исх. № {f['letter_number']} от {f['letter_date']}")
    _para(doc, f"Кому: {f['addressee_org']}, {f['addressee_person']}")
    _para(doc, f"Тема: {f['subject']}")
    _para(doc, "Уважаемая Ольга Львовна!")
    _para(
        doc,
        "Просим направить в наш адрес график поставок на второй квартал текущего года.",
    )
    _para(doc, "Ответственное лицо: начальник отдела снабжения.")
    _para(doc, "")
    _para(doc, f"Отправитель: {f['sender']}")
    return doc


def _build_order(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"Организация: {f['organization']}")
    # Number and date exist ONLY in the table.
    _table(doc, [["Номер приказа", f["order_number"]], ["Дата приказа", f["order_date"]]])
    _para(doc, "")
    _para(doc, "ПРИКАЗЫВАЮ:")
    _para(doc, f"1. Премировать {f['employee']}, {f['position']}, в размере {f['premium']} BYN.")
    _para(doc, f"2. Бухгалтерии организации {f['organization']} произвести выплату.")
    _para(doc, "Основание: служебная записка руководителя подразделения.")
    return doc


def _build_invoice(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['invoice_date']}", style="Heading 1")
    _para(doc, f"Плательщик: {f['payer']}, УНП {f['payer_unp']}")
    _para(doc, f"Получатель: {f['payee']}, УНП {f['payee_unp']}")
    _para(doc, "")
    _table(
        doc,
        [
            ["№", "Наименование", "Кол-во", "Сумма"],
            ["1", "Сопровождение серверного оборудования", "1", f["amount"]],
            ["", "В том числе НДС", "", f["vat"]],
            ["", "Итого", "", f["amount"]],
        ],
    )
    _para(doc, "")
    _para(doc, "Банковские реквизиты получателя:")
    _table(
        doc,
        [
            ["Получатель", f"{f['payee']}, УНП {f['payee_unp']}"],
            ["Расчётный счёт", f["account"]],
            ["Банк", f"{f['bank']}, BIC {f['bic']}"],
        ],
    )
    _para(doc, "")
    _para(doc, "Оплата счёта означает согласие с условиями оказания услуг.")
    return doc


def _build_invoice_footer(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    # The title carries no number: the only copy is in the page footer.
    _para(doc, "Счёт на оплату", style="Heading 1")
    _para(doc, f"Получатель: {f['payee']}")
    _para(doc, "")
    _table(
        doc,
        [
            ["№", "Наименование", "Кол-во", "Сумма"],
            ["1", "Обслуживание оргтехники", "1", f["amount"]],
        ],
    )
    _para(doc, "")
    _para(doc, "Счёт действителен к оплате в течение трёх банковских дней.")
    footer = doc.sections[0].footer
    footer.paragraphs[0].text = f"Счёт № {f['invoice_number']} от {f['invoice_date']}"
    return doc


def _build_memo(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"№ {f['memo_number']} от {f['memo_date']}")
    _para(doc, f"Адресат: директору {spec.correspondent}")
    _para(doc, f"Автор: {f['author']}")
    _para(doc, f"Тема: о {f['topic']}.")
    _para(
        doc,
        f"Прошу согласовать выделение средств в размере {f['amount']} BYN на закупку по приложенной спецификации.",
    )
    _para(doc, "Причина: истечение срока гарантии на действующие серверы.")
    _para(doc, f"Дата: {f['memo_date']}")
    _para(doc, f"Подпись: {f['author']}")
    return doc


def _build_contract_lease(spec: HDocSpec) -> Any:
    """3-page lease: rent in the body, lessor's bank details only in Appendix № 1."""
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['contract_date']}", style="Heading 1")
    _para(doc, "г. Минск")
    _para(doc, f"Арендодатель: {f['lessor']}, УНП {f['lessor_unp']}")
    _para(doc, f"Арендатор: {f['lessee']}")
    _para(doc, "")
    _para(doc, "1. Предмет договора", style="Heading 2")
    _para(doc, "1.1. Арендодатель передаёт, а Арендатор принимает во временное владение офисные помещения.")
    _para(doc, "1.2. Помещения используются под офис и не подлежат субаренде без согласия Арендодателя.")
    _para(doc, "1.3. Передача оформляется актом приёма-передачи.")
    _para(doc, "1.4. Арендатор поддерживает помещения в надлежащем состоянии.")
    _para(doc, "")
    _para(doc, "2. Арендная плата", style="Heading 2")
    _para(doc, f"2.1. Арендная плата составляет {f['rent']} BYN в месяц.")
    _para(doc, "2.2. Оплата производится не позднее пятого числа оплачиваемого месяца.")
    _para(doc, "2.3. Арендодатель вправе индексировать плату не чаще одного раза в год.")
    _para(doc, "")
    _para(doc, "3. Срок и ответственность", style="Heading 2")
    _para(doc, f"3.1. Срок аренды — {f['term']} с даты подписания акта")
    _para(doc, f"3.2. За просрочку оплаты начисляется пеня {f['penalty']}.")
    _para(doc, "3.3. Стороны освобождаются от ответственности при форс-мажоре.")
    doc.add_page_break()
    _para(doc, "4. Прочие условия", style="Heading 2")
    _para(doc, "4.1. Изменения оформляются дополнительными соглашениями.")
    _para(doc, "4.2. Договор составлен в двух экземплярах.")
    # Appendix № 1 — the lessor's bank details live here only.
    doc.add_page_break()
    _para(doc, "Приложение № 1 к договору", style="Heading 2")
    _para(doc, "Банковские реквизиты Арендодателя:")
    _table(
        doc,
        [
            ["Получатель", f"{f['lessor']}, УНП {f['lessor_unp']}"],
            ["Расчётный счёт", f["lessor_account"]],
            ["Банк", f"ОАО «Приорбанк», BIC {f['lessor_bic']}"],
        ],
    )
    _para(doc, "Приложение является неотъемлемой частью договора.")
    return doc


def _build_contract_one_page(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['contract_date']}", style="Heading 1")
    _para(doc, f"Поставщик: {f['supplier']}")
    _para(doc, f"Покупатель: {f['customer']}")
    _para(doc, f"Сумма договора: {f['amount']} BYN.")
    _para(doc, "1. Поставщик обязуется поставить товар, Покупатель — принять и оплатить.")
    _para(doc, "2. Срок поставки — 14 календарных дней с даты подписания.")
    _para(doc, "3. Споры разрешаются в порядке, установленном законодательством.")
    _signatures(doc, f["customer"], f["supplier"])
    return doc


def _build_empty(spec: HDocSpec) -> Any:
    _ = spec
    doc = _document()
    doc.add_paragraph("")
    return doc


_BUILDERS: dict[str, Any] = {
    "act": _build_act,
    "letter": _build_letter,
    "order": _build_order,
    "invoice": _build_invoice,
    "contract": _build_contract_one_page,
    "memo": _build_memo,
    "empty": _build_empty,
}

#: Keys whose layout differs from the kind default (footer probe, appendix lease).
_SPECIAL_BUILDERS: dict[str, Any] = {
    "t_invoice_footer": _build_invoice_footer,
    "t_contract_lease": _build_contract_lease,
}


def _build_test_document(spec: HDocSpec) -> Any:
    builder = _SPECIAL_BUILDERS.get(spec.key) or _BUILDERS[spec.kind]
    return builder(spec)


def build_test_docx_bytes(spec: HDocSpec) -> bytes:
    """Write one test-set source to ``.docx`` bytes through python-docx."""
    if spec.kind == "corrupt":
        return H_CORRUPT_BYTES
    doc = _build_test_document(spec)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def h_test_docx_path(key: str) -> Path:
    spec = AGENT_H_TEST_DOCS[key]
    return H_TEST_DOCS_DIR / spec.filename


def ensure_h_test_docs(*, force: bool = False) -> list[Path]:
    """Materialise every test-set document under ``tests/fixtures/agent_h_test/docs``."""
    H_TEST_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for spec in AGENT_H_TEST_DOCS.values():
        path = H_TEST_DOCS_DIR / spec.filename
        if path.is_file() and not force:
            written.append(path)
            continue
        path.write_bytes(build_test_docx_bytes(spec))
        written.append(path)
    return written


async def load_h_test_doc_text(key: str) -> str:
    """Parse one test fixture with the production ``DocxParser``."""
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    path = h_test_docx_path(key)
    parser = DocxParser(max_chars=_PARSE_MAX_CHARS)
    parsed = await parser.parse(path.read_bytes(), mime_type=_DOCX_MIME, filename=path.name)
    return "\n\n".join(page.text for page in parsed.pages if page.text.strip())


def all_test_source_texts(case: AgentHCase) -> str:
    """Concatenated raw text of every document a test case uses."""
    parts = [raw_docx_text(build_test_docx_bytes(doc_by_key_test(key))) for key in case.doc_keys]
    return "\n".join(part for part in parts if part)


def parse_gaps_for_test_case(case: AgentHCase, parsed_texts: Iterable[str]) -> tuple[str, ...]:
    """Required values present in the docx XML but missing from the parsed text."""
    parsed = "\n".join(parsed_texts).casefold()
    raw = all_test_source_texts(case).casefold()
    return tuple(needle for needle in case.required_needles if needle.casefold() in raw and needle.casefold() not in parsed)


def doc_by_key_test(key: str) -> HDocSpec:
    try:
        return AGENT_H_TEST_DOCS[key]
    except KeyError as exc:
        msg = f"unknown test-set document: {key}"
        raise KeyError(msg) from exc


def h_test_case_by_id(case_id: str) -> AgentHCase:
    for case in AGENT_H_TEST_CASES:
        if case.case_id == case_id:
            return case
    msg = f"unknown Agent-H test case: {case_id}"
    raise KeyError(msg)


__all__ = [
    "H_TEST_DOCS_DIR",
    "H_TEST_FIXTURES_ROOT",
    "all_test_source_texts",
    "build_test_docx_bytes",
    "doc_by_key_test",
    "ensure_h_test_docs",
    "h_test_case_by_id",
    "h_test_docx_path",
    "load_h_test_doc_text",
    "parse_gaps_for_test_case",
]
