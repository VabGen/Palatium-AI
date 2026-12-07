# src/palatium_ai/application/agents/evals/agent_h/heldout_fixtures.py

"""Synthetic ``.docx`` sources for the held-out H41–H60 set.

Same discipline as the other two sets: documents are written with python-docx and read
back through the production ``DocxParser``; every literal the grader expects is planted
from the spec's field map. What is new here is the *layout*: a two-column
«Арендодатель / Арендатор» table, «Название: значение» bullets, header/footer-only
requisites, a footnote-only sum and a block content control (``w:sdt``) — the layouts
the G/B strengthening pass targets.

Kept in its own module so the dev and test harnesses stay untouched while the third set
is measured.
"""

from __future__ import annotations

import html
import io

from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, ZipFile

from palatium_ai.application.agents.evals.agent_h.fixtures import raw_docx_text
from palatium_ai.domain.mcp.agent_h_eval import AgentHCase, HDocSpec
from palatium_ai.domain.mcp.agent_h_heldout_eval import (
    HELDOUT_CASES,
    HELDOUT_DOCS,
    HeldoutDocSpec,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PARSE_MAX_CHARS = 200_000

#: ``heldout_fixtures.py`` → agent_h → evals → agents → application → palatium_ai → src → <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[6]
HELDOUT_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "agent_h_heldout"
HELDOUT_DOCS_DIR = HELDOUT_FIXTURES_ROOT / "docs"

_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_W_SECT_PR = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}sectPr"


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


def _append_sdt_paragraph(doc: Any, text: str) -> None:
    """Append one block-level content control holding a single paragraph."""
    from docx.oxml import OxmlElement

    control = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    node = OxmlElement("w:t")
    node.text = text
    node.set(_XML_SPACE, "preserve")
    run.append(node)
    paragraph.append(run)
    content.append(paragraph)
    control.append(content)
    # ``w:sectPr`` must stay the last body child (Word's section properties); appending
    # after it would move the control out of the document flow.
    body = doc.element.body
    sect_pr = body.find(_W_SECT_PR)
    if sect_pr is not None:
        sect_pr.addprevious(control)
    else:
        body.append(control)


def _with_footnotes(data: bytes, note_text: str) -> bytes:
    """Add a ``word/footnotes.xml`` part carrying one real note.

    python-docx has no footnotes API, so the part is written into the saved package; the
    production parser reads it straight from the zip. A separator record is included
    because Word always writes one and the parser must skip it.
    """
    notes = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>separator</w:t></w:r></w:p></w:footnote>'
        f'<w:footnote w:id="1"><w:p><w:r><w:t>{html.escape(note_text)}</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    )
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as source, ZipFile(out, "w", ZIP_DEFLATED) as target:
        for item in source.infolist():
            target.writestr(item, source.read(item.filename))
        target.writestr("word/footnotes.xml", notes)
    return out.getvalue()


def _build_lease_two_column(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Договор аренды № {f['lease_number']} от {f['lease_date']}")
    _table(
        doc,
        [
            ("Арендодатель", "Арендатор"),
            (f["landlord"], f["tenant"]),
            (f"УНП {f['landlord_unp']}", f"УНП {f['tenant_unp']}"),
        ],
    )
    _para(doc, f"Арендная плата: {f['rent']} в месяц.")
    _para(doc, f"Срок аренды: {f['term']}.")
    _para(doc, "Банковские реквизиты арендодателя:")
    _para(doc, f"Расчётный счёт: {f['account']}")
    _para(doc, f"БИК: {f['bic']}")
    _para(doc, f"Банк: {f['bank']}")
    return doc


def _build_lease_header(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    doc.sections[0].header.paragraphs[0].text = f"Договор аренды № {f['lease_number']} от {f['lease_date']}"
    _para(doc, "ДОГОВОР АРЕНДЫ")
    _para(doc, f"Арендодатель: {f['landlord']}")
    _para(doc, f"Арендатор: {f['tenant']}")
    _para(doc, f"Арендная плата: {f['rent']} в месяц.")
    return doc


def _build_poa_list(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, f"ДОВЕРЕННОСТЬ № {f['number']}")
    _para(doc, f"г. Минск, {f['date']}")
    _para(doc, f"Доверитель: {f['principal']}", style="List Bullet")
    _para(doc, f"Поверенный: {f['attorney']}", style="List Bullet")
    _para(doc, f"Предмет поручения: {f['subject']}", style="List Bullet")
    _para(doc, f"Доверенность действует до {f['valid_until']}", style="List Bullet")
    return doc


def _build_waybill_header(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    doc.sections[0].header.paragraphs[0].text = f"Накладная № {f['number']} от {f['date']}"
    _para(doc, "ТОВАРНАЯ НАКЛАДНАЯ")
    _table(
        doc,
        [
            ("Грузоотправитель", f["shipper"]),
            ("Грузополучатель", f["consignee"]),
            ("Товар", f["item"]),
            ("Количество", f["quantity"]),
        ],
    )
    _para(doc, f"Итого: {f['total']}")
    return doc


def _build_recon_footer(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Стороны: ООО «Липа» и {f['counterparty']}")
    _para(doc, f"Период сверки: {f['period']}")
    doc.sections[0].footer.paragraphs[0].text = f"Сальдо на 30.06.2026: {f['balance']}"
    return doc


def _build_claim_footnote(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Исх. № {f['number']} от {f['date']}")
    _para(doc, f"Отправитель: {f['sender']}")
    _para(doc, f"Адресат: {f['addressee']}")
    _para(doc, f"Причина: {f['reason']}.")
    _para(doc, "Сумма претензии указана в сноске.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return _with_footnotes(buffer.getvalue(), f"Сумма претензии: {f['amount']}")


def _build_travel_order_sdt(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Приказ № {f['number']} от {f['date']}")
    _para(doc, f"Командировать {f['employee']}.")
    _append_sdt_paragraph(doc, f"Место командирования: {f['destination']}")
    _append_sdt_paragraph(doc, f"Срок командировки: {f['term']}")
    _para(doc, "Основание: служебное задание.")
    return doc


def _build_estimate_table(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Заказчик: {f['customer']}")
    _table(doc, [("Работа", "Стоимость"), ("Монтаж вентиляции", f["total"])])
    _para(doc, f"Итого по смете: {f['total']}")
    return doc


def _build_act_no_bank(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, spec.title)
    _para(doc, f"Дата: {f['date']}")
    _para(doc, f"Заказчик: {f['customer']}")
    _para(doc, f"Исполнитель: {f['executor']}")
    _para(doc, f"Стоимость работ: {f['amount']}.")
    return doc


def _build_blank_scan(spec: HeldoutDocSpec) -> Any:
    doc = _document()
    _para(doc, "")
    return doc


def _build_memo(spec: HeldoutDocSpec) -> Any:
    f = spec.fields
    doc = _document()
    _para(doc, "СЛУЖЕБНАЯ ЗАПИСКА")
    _para(doc, f"Автор: {f['author']}")
    _para(doc, f"Прошу согласовать закупку картриджей на сумму {f['amount']}.")
    return doc


#: Builders keyed by precise document type (a layout, not a scenario phrase).
_BUILDERS = {
    "lease_two_column": _build_lease_two_column,
    "lease_header": _build_lease_header,
    "poa_list": _build_poa_list,
    "waybill_header": _build_waybill_header,
    "recon_footer": _build_recon_footer,
    "claim_footnote": _build_claim_footnote,
    "travel_order_sdt": _build_travel_order_sdt,
    "estimate_table": _build_estimate_table,
    "act_no_bank": _build_act_no_bank,
    "blank_scan": _build_blank_scan,
    "memo": _build_memo,
}

#: Layout per document key.
_LAYOUT_BY_KEY = {
    "h4_lease_two_col": "lease_two_column",
    "h4_lease_header": "lease_header",
    "h4_poa_list": "poa_list",
    "h4_waybill": "waybill_header",
    "h4_recon": "recon_footer",
    "h4_claim": "claim_footnote",
    "h4_travel": "travel_order_sdt",
    "h4_estimate": "estimate_table",
    "h4_act_no_bank": "act_no_bank",
    "h4_blank": "blank_scan",
    "h4_memo": "memo",
}


def heldout_doc_spec(key: str) -> HeldoutDocSpec:
    try:
        return HELDOUT_DOCS[key]
    except KeyError as exc:
        msg = f"unknown held-out document: {key}"
        raise KeyError(msg) from exc


def build_heldout_docx_bytes(spec: HDocSpec) -> bytes:
    """Write one held-out source to ``.docx`` bytes through python-docx."""
    doc_spec = heldout_doc_spec(spec.key)
    doc = _BUILDERS[_LAYOUT_BY_KEY[doc_spec.key]](doc_spec)
    if isinstance(doc, bytes):
        return doc
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def heldout_docx_path(key: str) -> Path:
    spec = heldout_doc_spec(key)
    return HELDOUT_DOCS_DIR / spec.filename


def ensure_heldout_docs(*, force: bool = False) -> list[Path]:
    """Materialise every held-out document under ``tests/fixtures/agent_h_heldout/docs``."""
    HELDOUT_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for spec in HELDOUT_DOCS.values():
        path = HELDOUT_DOCS_DIR / spec.filename
        if path.is_file() and not force:
            written.append(path)
            continue
        path.write_bytes(build_heldout_docx_bytes(spec.as_h_doc_spec()))
        written.append(path)
    return written


async def load_heldout_doc_text(key: str) -> str:
    """Parse one held-out fixture with the production ``DocxParser``."""
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    path = heldout_docx_path(key)
    parser = DocxParser(max_chars=_PARSE_MAX_CHARS)
    parsed = await parser.parse(path.read_bytes(), mime_type=_DOCX_MIME, filename=path.name)
    return "\n\n".join(page.text for page in parsed.pages if page.text.strip())


def all_heldout_source_texts(case: AgentHCase) -> str:
    """Concatenated raw text of every document a held-out case uses."""
    parts = [raw_docx_text(build_heldout_docx_bytes(heldout_doc_spec(key).as_h_doc_spec())) for key in case.doc_keys]
    return "\n".join(part for part in parts if part)


def parse_gaps_for_heldout_case(case: AgentHCase, parsed_texts: Iterable[str]) -> tuple[str, ...]:
    """Required values present in the docx XML but missing from the parsed text."""
    parsed = "\n".join(parsed_texts).casefold()
    raw = all_heldout_source_texts(case).casefold()
    return tuple(needle for needle in case.required_needles if needle.casefold() in raw and needle.casefold() not in parsed)


def h_heldout_case_by_id(case_id: str) -> AgentHCase:
    for case in HELDOUT_CASES:
        if case.case_id == case_id:
            return case
    msg = f"unknown held-out Agent-H case: {case_id}"
    raise KeyError(msg)


__all__ = [
    "HELDOUT_DOCS_DIR",
    "HELDOUT_FIXTURES_ROOT",
    "all_heldout_source_texts",
    "build_heldout_docx_bytes",
    "ensure_heldout_docs",
    "h_heldout_case_by_id",
    "heldout_doc_spec",
    "heldout_docx_path",
    "load_heldout_doc_text",
    "parse_gaps_for_heldout_case",
]
