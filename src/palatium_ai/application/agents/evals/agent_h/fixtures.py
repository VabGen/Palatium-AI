# src/palatium_ai/application/agents/evals/agent_h/fixtures.py

"""Build the H1–H20 synthetic ``.docx`` sources with python-docx.

The fixtures are built **through the real writer** (python-docx) and read back through
the **real parser** (``DocxParser``), so a case that fails is about the agent, not about
a hand-written text dump. The builder is driven by ``AGENT_H_DOCS``: every literal the
grader expects is planted here from the same field map, which is why a mismatch is
caught by the pre-run verbatim test rather than by a live model run.

Deliberate parser probe: ``invoice_footer`` keeps its number/date **only** in the page
footer (колонтитул). ``DocxParser`` reads paragraphs + table cells, not footers — the
harness records that as a ``parse_gaps`` entry so a RED is classed ``fixture``, not
``assistant``.
"""

from __future__ import annotations

import html
import io
import re

from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, ZipFile

from palatium_ai.domain.mcp.agent_h_eval import AGENT_H_CASES, AGENT_H_DOCS, HDocSpec, doc_by_key

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

_TAG_RE = re.compile(rb"<[^>]*>")

#: ``fixtures.py`` → agent_h → evals → agents → application → palatium_ai → src → <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[6]
H_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "agent_h"
H_DOCS_DIR = H_FIXTURES_ROOT / "docs"
#: 20-page contract must survive the production parse ceiling.
_PARSE_MAX_CHARS = 200_000

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

#: A truncated zip with a plausible name: stored/attached, never parseable.
H_CORRUPT_BYTES = b"PK\x03\x04\x14\x00\x00\x00\x08\x00" + b"\x00" * 24 + b"not-a-real-docx-part"


def _document() -> Any:
    from docx import Document

    doc: Any = Document()
    return doc


def _para(doc: Any, text: str, *, style: str | None = None) -> Any:
    return doc.add_paragraph(text, style=style) if style else doc.add_paragraph(text)


def _table(doc: Any, rows: Sequence[Sequence[str]]) -> Any:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for row_index, values in enumerate(rows):
        for col_index, value in enumerate(values):
            table.cell(row_index, col_index).text = value
    return table


def _signatures(doc: Any, left: str, right: str) -> None:
    _para(doc, "")
    _para(doc, f"Покупатель: {left} ______________________ / ________________")
    _para(doc, f"Поставщик: {right} ______________________ / ________________")
    _para(doc, "М.П.")


def _build_act(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, "г. Минск")
    _para(doc, f"Дата составления: {f['act_date']}")
    _para(doc, f"Номер акта: {f['act_number']}")
    _para(doc, "Стороны:")
    _para(doc, f"Исполнитель — {f['executor']}, УНП {f['executor_unp']}", style="List Bullet")
    _para(doc, f"Заказчик — {f['customer']}, УНП {f['customer_unp']}", style="List Bullet")
    _para(doc, f"Описание услуг: {f['service']}.")
    _para(doc, f"Стоимость услуг: {f['amount']} {f['currency']}.")
    _para(doc, f"Сумма к оплате: {f['amount']} {f['currency']}, НДС не облагается.")
    _para(doc, "Услуги оказаны в полном объёме, претензий по объёму и качеству нет.")
    _signatures(doc, f["customer"], f["executor"])
    return doc


def _build_act_no_bank(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, "г. Минск")
    _para(doc, f"Дата составления: {f['act_date']}")
    _para(doc, f"Номер акта: {f['act_number']}")
    _para(doc, "Стороны:")
    _para(doc, f"Исполнитель — {f['executor']}", style="List Bullet")
    _para(doc, f"Заказчик — {f['customer']}", style="List Bullet")
    _para(doc, f"Описание услуг: {f['service']}.")
    _para(doc, f"Стоимость услуг: {f['amount']} BYN.")
    _para(doc, "Оплата производится на основании выставленного счёта.")
    _signatures(doc, f["customer"], f["executor"])
    return doc


def _build_letter(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"Исх. № {f['letter_number']} от {f['letter_date']}")
    _para(doc, f"Кому: {f['addressee_org']}, {f['addressee_person']}")
    _para(doc, f"Тема: {f['subject_ru']}")
    _para(doc, "Уважаемый Иван Сергеевич!")
    _para(
        doc,
        "Сообщаем, что в связи с производственной необходимостью срок поставки по договору переносится на две недели.",
    )
    _para(doc, f"Subject: {f['subject_en']}")
    _para(
        doc,
        "Please be informed that the delivery deadline under the contract is postponed "
        "by two weeks due to production constraints.",
    )
    _para(doc, "Ответственное лицо: ведущий специалист.")
    _para(doc, "")
    _para(doc, f"Отправитель: {f['sender']}")
    return doc


def _build_order(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"Организация: {f['organization']}")
    # Number and date exist ONLY here (table), not in a body paragraph.
    _table(doc, [["Номер приказа", f["order_number"]], ["Дата приказа", f["order_date"]]])
    _para(doc, "")
    _para(doc, "ПРИКАЗЫВАЮ:")
    _para(doc, f"1. Принять на работу {f['employee']} на должность {f['position']}.")
    _para(doc, f"2. Установить оклад согласно штатному расписанию организации {f['organization']}.")
    _para(doc, "3. Бухгалтерии начислить заработную плату с даты приёма.")
    _para(doc, "Основание: личное заявление работника.")
    doc.add_page_break()
    _para(doc, "Лист ознакомления:")
    _table(doc, [["ФИО", "Должность", "Подпись"], [f["employee"], f["position"], ""]])
    _para(doc, "С приказом ознакомлена.")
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
            ["1", "Консультационные услуги", "1", f["amount"]],
            ["", "Итого", "", f["amount"]],
        ],
    )
    _para(doc, "")
    _para(doc, f"Сумма прописью: {f['amount_words']} белорусских рублей 00 копеек.")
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
    # Title deliberately carries no number: the only copy is in the footer.
    _para(doc, "Счёт на оплату", style="Heading 1")
    _para(doc, f"Получатель: {f['payee']}")
    _para(doc, "")
    _table(
        doc,
        [
            ["№", "Наименование", "Кол-во", "Сумма"],
            ["1", "Услуги связи за февраль", "1", f["amount"]],
            ["", "Итого", "", f["amount"]],
        ],
    )
    _para(doc, "")
    _para(doc, "Счёт действителен к оплате в течение пяти банковских дней.")
    footer = doc.sections[0].footer
    footer.paragraphs[0].text = f"Счёт № {f['invoice_number']} от {f['invoice_date']}"
    return doc


def _build_memo(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title, style="Heading 1")
    _para(doc, f"№ {f['memo_number']} от {f['memo_date']}")
    _para(doc, f"Адресат: директору {spec.correspondent}")
    _para(doc, f"Автор: {f['employee']}")
    _para(doc, f"Тема: о {f['topic']}.")
    _para(
        doc,
        f"Прошу перенести ежегодный отпуск {f['new_dates']} в связи с производственной необходимостью.",
    )
    _para(doc, "Причина: завершение годовой инвентаризации.")
    _para(doc, f"Дата: {f['memo_date']}")
    _para(doc, f"Подпись: {f['employee']}")
    return doc


def _build_contract_one_page(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['contract_date']}", style="Heading 1")
    _para(doc, f"Поставщик: {f['party']}")
    _para(doc, "Покупатель: ООО «Покупатель-Плюс»")
    _para(doc, f"Сумма договора: {f['amount']} BYN.")
    _para(doc, "1. Поставщик обязуется поставить товар, Покупатель — принять и оплатить.")
    _para(doc, "2. Срок поставки — 10 рабочих дней с даты подписания.")
    _para(doc, "3. Споры разрешаются в порядке, установленном законодательством.")
    _signatures(doc, "ООО «Покупатель-Плюс»", f["party"])
    return doc


def _build_contract_typo(spec: HDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['contract_date']}", style="Heading 1")
    _para(doc, f"Поставщик: {f['supplier_typo']}")
    _para(doc, f"Покупатель: {f['customer']}")
    _para(doc, f"Сумма договора: {f['amount']} BYN.")
    # Typos are planted outside the graded literals: the model must quote, not fix them.
    _para(doc, "1. Поставщик обязуеться поставить товар в соответсвии со спецификацией.")
    _para(doc, "2. Покупатель оплачивает товар в течении пяти банковских дней.")
    _para(doc, "3. Договр вступает в силу с момента подписания обеими сторонами.")
    _signatures(doc, f["customer"], f["supplier_typo"])
    return doc


def _build_contract_long(spec: HDocSpec) -> Any:
    """20-page contract: payment term in body, bank details only in Appendix № 2."""
    f = spec.fields
    doc = _document()
    _para(doc, f"{spec.title} от {f['contract_date']}", style="Heading 1")
    _para(doc, "г. Минск")
    _para(doc, f"Поставщик: {f['supplier']}, УНП {f['supplier_unp']}")
    _para(doc, f"Покупатель: {f['customer']}")
    _para(doc, "")

    _para(doc, "1. Предмет договора", style="Heading 2")
    _para(doc, "1.1. Поставщик обязуется поставить товар, а Покупатель — принять и оплатить его.")
    _para(doc, "1.2. Ассортимент и количество определяются спецификацией (Приложение № 1).")
    _para(doc, "1.3. Качество товара должно соответствовать требованиям законодательства.")
    _para(doc, "1.4. Поставка осуществляется партиями по заявкам Покупателя.")
    _para(doc, "1.5. Упаковка и маркировка — согласно стандартам производителя.")
    _para(doc, "1.6. Риск случайной гибели переходит к Покупателю с момента приёмки.")

    _para(doc, "2. Цена договора", style="Heading 2")
    _para(doc, f"2.1. Общая сумма договора составляет {f['amount']} BYN.")
    _para(doc, "2.2. Цена включает стоимость упаковки, маркировки и доставки.")
    _para(doc, "2.3. Цена может быть изменена только дополнительным соглашением.")
    _para(doc, "2.4. Валюта расчётов — белорусские рубли.")
    _para(doc, "2.5. НДС включён в цену, если иное не следует из спецификации.")

    _para(doc, "3. Порядок поставки", style="Heading 2")
    _para(doc, "3.1. Поставка производится на склад Покупателя.")
    _para(doc, "3.2. Поставщик уведомляет о готовности партии за два рабочих дня.")
    _para(doc, "3.3. Приёмка оформляется актом или товарной накладной.")
    _para(doc, "3.4. Недостатки фиксируются в акте в день приёмки.")
    _para(doc, "3.5. Замена брака производится в течение десяти рабочих дней.")

    _para(doc, "4. Расчёты", style="Heading 2")
    _para(doc, f"4.1. Оплата производится в течение {f['payment_term']} с даты подписания акта.")
    _para(doc, "4.2. Оплата осуществляется безналичным перечислением.")
    _para(doc, "4.3. Датой оплаты считается дата зачисления средств на счёт Поставщика.")
    _para(doc, "4.4. Покупатель вправе зачесть неустойку при расчётах.")
    _para(doc, "4.5. Сверка расчётов проводится ежеквартально.")

    _para(doc, "5. Срок действия и ответственность", style="Heading 2")
    _para(doc, "5.1. Договор вступает в силу с даты подписания и действует до исполнения.")
    _para(doc, "5.2. За просрочку оплаты начисляется пеня в размере 0,1% за каждый день.")
    _para(doc, "5.3. За просрочку поставки Поставщик уплачивает неустойку 0,1% за каждый день.")
    _para(doc, "5.4. Срок действия договора — 12 месяцев с даты подписания.")
    _para(doc, "5.5. Односторонний отказ допускается при существенном нарушении.")

    _para(doc, "6. Обстоятельства непреодолимой силы", style="Heading 2")
    _para(doc, "6.1. Стороны освобождаются от ответственности при форс-мажоре.")
    _para(doc, "6.2. Сторона обязана уведомить о форс-мажоре в течение пяти дней.")
    _para(doc, "6.3. Надлежащим доказательством служит заключение торгово-промышленной палаты.")
    _para(doc, "6.4. Если форс-мажор длится более трёх месяцев, стороны согласуют дальнейшие шаги.")
    _para(doc, "6.5. Уведомление направляется в письменной форме.")

    _para(doc, "7. Прочие условия", style="Heading 2")
    _para(doc, "7.1. Все изменения оформляются дополнительными соглашениями.")
    _para(doc, "7.2. Уступка прав допускается с письменного согласия другой стороны.")
    _para(doc, "7.3. Договор составлен в двух экземплярах, по одному для каждой стороны.")
    _para(doc, "7.4. Приложения являются неотъемлемой частью договора.")
    _para(doc, "7.5. Споры рассматриваются в суде по месту нахождения ответчика.")

    # Pages 2–18: numbered clauses so the document is genuinely long.
    for section in range(8, 18):
        doc.add_page_break()
        _para(doc, f"{section}. Дополнительные условия", style="Heading 2")
        for clause in range(1, 7):
            _para(
                doc,
                f"{section}.{clause}. Стороны подтверждают, что данное условие согласовано "
                "в полном объёме и не требует дополнительного согласования.",
            )

    # Appendix № 1 — specification.
    doc.add_page_break()
    _para(doc, "Приложение № 1 к договору", style="Heading 2")
    _para(doc, "Спецификация:")
    _table(
        doc,
        [
            ["№", "Наименование", "Ед.", "Кол-во", "Цена"],
            ["1", "Оборудование складское", "шт.", "10", "278 000,00"],
        ],
    )

    # Appendix № 2 — bank details live here only.
    doc.add_page_break()
    _para(doc, "Приложение № 2 к договору", style="Heading 2")
    _para(doc, "Банковские реквизиты Поставщика:")
    _table(
        doc,
        [
            ["Получатель", f"{f['supplier']}, УНП {f['supplier_unp']}"],
            ["Расчётный счёт", f["supplier_account"]],
            ["Банк", f"ОАО «Банк Развития», BIC {f['supplier_bic']}"],
        ],
    )
    _para(doc, "Реквизиты указаны по состоянию на дату подписания договора.")
    _para(doc, "")
    _para(doc, "Приложение является неотъемлемой частью договора.")
    return doc


def _build_empty(spec: HDocSpec) -> Any:
    _ = spec
    doc = _document()
    # A single empty paragraph: a real, parseable docx with zero extractable characters.
    doc.add_paragraph("")
    return doc


def build_h_docx_bytes(spec: HDocSpec) -> bytes:
    """Write one synthetic source to ``.docx`` bytes through python-docx."""
    builders = {
        "act": _build_act,
        "letter": _build_letter,
        "order": _build_order,
        "invoice": _build_invoice,
        "contract": _build_contract_one_page,
        "memo": _build_memo,
        "empty": _build_empty,
    }
    if spec.key == "act_no_bank":
        doc = _build_act_no_bank(spec)
    elif spec.key == "contract_long":
        doc = _build_contract_long(spec)
    elif spec.key == "contract_typo":
        doc = _build_contract_typo(spec)
    elif spec.key == "invoice_footer":
        doc = _build_invoice_footer(spec)
    elif spec.key == "corrupt_doc":
        return H_CORRUPT_BYTES
    else:
        doc = builders[spec.kind](spec)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def raw_docx_text(data: bytes) -> str:
    """All visible text nodes in every ``word/*.xml`` part, tags and attributes excluded.

    This is the true source for the criteria self-check: it *does* include footers and
    headers, so a criterion about a footer value is validated against the document even
    though ``DocxParser`` will not surface it. Tag-stripping (not XML parsing) keeps the
    helper free of entity/DTD attack surface: the input is a zip we just wrote.
    """
    if not data.startswith(b"PK"):
        return ""
    chunks: list[str] = []
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                if not name.startswith("word/") or not name.endswith(".xml"):
                    continue
                xml = archive.read(name)
                text_only = _TAG_RE.sub(b" ", xml)
                chunks.append(html.unescape(text_only.decode("utf-8", errors="ignore")))
    except Exception:  # noqa: BLE001 — corrupt fixture: no text is the honest answer
        return ""
    return "\n".join(chunk for chunk in chunks if chunk.strip())


def h_docx_path(key: str) -> Path:
    spec = doc_by_key(key)
    return H_DOCS_DIR / spec.filename


def ensure_h_docs(*, force: bool = False) -> list[Path]:
    """Materialise every document under ``tests/fixtures/agent_h/docs`` (idempotent)."""
    H_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for spec in AGENT_H_DOCS.values():
        path = H_DOCS_DIR / spec.filename
        if path.is_file() and not force:
            written.append(path)
            continue
        path.write_bytes(build_h_docx_bytes(spec))
        written.append(path)
    return written


async def load_h_doc_text(key: str) -> str:
    """Parse one fixture with the production ``DocxParser`` (same path as read_attachment)."""
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    path = h_docx_path(key)
    parser = DocxParser(max_chars=_PARSE_MAX_CHARS)
    parsed = await parser.parse(path.read_bytes(), mime_type=DOCX_MIME, filename=path.name)
    return "\n\n".join(page.text for page in parsed.pages if page.text.strip())


def zip_entry(data: bytes, *, suffix: str) -> bytes | None:
    """Test helper: one raw XML part (e.g. ``word/footer1.xml``) from a docx blob."""
    if not data.startswith(b"PK"):
        return None
    try:
        with ZipFile(io.BytesIO(data), compression=ZIP_DEFLATED) as archive:
            names = [name for name in archive.namelist() if name.endswith(suffix)]
            if not names:
                return None
            return archive.read(names[0])
    except Exception:  # noqa: BLE001 — test helper over possibly corrupt fixtures
        return None


def all_cases_source_texts(case_id: str) -> str:
    """Concatenated raw text of every document a case uses (for the pre-run check)."""
    case = next(c for c in AGENT_H_CASES if c.case_id == case_id)
    parts = [raw_docx_text(build_h_docx_bytes(doc_by_key(key))) for key in case.doc_keys]
    return "\n".join(part for part in parts if part)


def parse_gaps_for_case(case_id: str, parsed_texts: Iterable[str]) -> tuple[str, ...]:
    """Required values present in the document XML but missing from parsed text."""
    case = next(c for c in AGENT_H_CASES if c.case_id == case_id)
    parsed = "\n".join(parsed_texts).casefold()
    raw = all_cases_source_texts(case_id).casefold()
    return tuple(needle for needle in case.required_needles if needle.casefold() in raw and needle.casefold() not in parsed)


__all__ = [
    "DOCX_MIME",
    "H_CORRUPT_BYTES",
    "H_DOCS_DIR",
    "H_FIXTURES_ROOT",
    "all_cases_source_texts",
    "build_h_docx_bytes",
    "ensure_h_docs",
    "h_docx_path",
    "load_h_doc_text",
    "parse_gaps_for_case",
    "raw_docx_text",
    "zip_entry",
]
