#!/usr/bin/env python3
# scripts/agent_n_n3_repro.py

"""P1c — reproduce N3 attachment pipeline without product-code changes.

Builds a synthetic ``Договор_оказания_услуг.docx`` (paragraphs + requisites table),
parses it with production ``DocxParser`` (same path as real ``read_attachment``),
and compares chunk / paragraph counts against the plain-text stub fixture.

Writes a short JSON summary next to the docx under ``tests/fixtures/agent_n/repro/``.
Langfuse/OTel is probed; if down, the doc notes «no live prod trace».
"""

from __future__ import annotations

import asyncio
import json
import sys

from io import BytesIO
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
_ROOT = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from docx import Document as DocxDocument  # noqa: E402

from palatium_ai.application.agents.text_ingestor.chunking import chunk_text  # noqa: E402
from palatium_ai.application.services.evidence_measure import coverage_from_answer  # noqa: E402
from palatium_ai.infrastructure.parsing.document_parser import DocxParser  # noqa: E402

FIXTURES = _ROOT / "tests" / "fixtures" / "agent_n"
REPRO_DIR = FIXTURES / "repro"
STUB_TXT = FIXTURES / "contract_87_fragments.txt"
DOCX_NAME = "Договор_оказания_услуг.docx"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
#: Production attachment parse budget order of magnitude (chars).
_PARSE_MAX_CHARS = 200_000


def _build_docx_bytes(stub_text: str) -> bytes:
    """Synthetic contract as docx: body paragraphs + a requisites table (prod-like)."""
    doc = DocxDocument()
    doc.add_heading("Договор оказания услуг № ДГ-87/26", level=0)
    for block in stub_text.split("\n\n"):
        line = block.strip()
        if not line:
            continue
        if line.startswith(("5. РЕКВИЗИТЫ", "РЕКВИЗИТЫ")):
            doc.add_heading("Реквизиты сторон", level=1)
            table = doc.add_table(rows=1, cols=4)
            hdr = table.rows[0].cells
            hdr[0].text = "Сторона"
            hdr[1].text = "р/с"
            hdr[2].text = "Банк"
            hdr[3].text = "БИК"
            row = table.add_row().cells
            row[0].text = "Заказчик ООО «Ромашка»"
            row[1].text = "BY00UNBS00000000000000000000"
            row[2].text = "ОАО «Банк А»"
            row[3].text = "UNBSBY2X"
            row2 = table.add_row().cells
            row2[0].text = "Исполнитель ООО «Вектор»"
            row2[1].text = "BY11UNBS11111111111111111111"
            row2[2].text = "ОАО «Банк Б»"
            row2[3].text = "UNBSBY2Y"
            continue
        doc.add_paragraph(line)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _paragraph_units(text: str) -> int:
    # Same axis evidence_measure uses for units_total (paragraph/sentence split).
    coverage = coverage_from_answer("", text, findings=(), unit_kind="paragraph")
    return int(coverage.units_total or 0)


async def _parse_docx(data: bytes) -> str:
    parser = DocxParser(max_chars=_PARSE_MAX_CHARS)
    parsed = await parser.parse(data, mime_type=DOCX_MIME, filename=DOCX_NAME)
    return "\n\n".join(page.text for page in parsed.pages if page.text.strip())


def _probe_langfuse() -> dict[str, object]:
    import urllib.error
    import urllib.request

    url = "http://127.0.0.1:3000/api/public/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return {"reachable": True, "status": resp.status, "url": url}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"reachable": False, "error": str(exc), "url": url}


async def main() -> int:
    REPRO_DIR.mkdir(parents=True, exist_ok=True)
    stub_text = STUB_TXT.read_text(encoding="utf-8")
    docx_bytes = _build_docx_bytes(stub_text)
    docx_path = REPRO_DIR / DOCX_NAME
    docx_path.write_bytes(docx_bytes)

    extracted = await _parse_docx(docx_bytes)
    stub_strategy, stub_chunks = chunk_text(stub_text, max_chars=1200)
    docx_strategy, docx_chunks = chunk_text(extracted, max_chars=1200)

    # Simulated «worker answered without quotes» → units_read from coverage metric.
    refusal_like = "В прочитанном источнике нет дословного подтверждения для ответа."
    stub_cov = coverage_from_answer(refusal_like, stub_text, findings=(), unit_kind="paragraph")
    docx_cov = coverage_from_answer(refusal_like, extracted, findings=(), unit_kind="paragraph")

    summary = {
        "_synthetic": True,
        "doc": DOCX_NAME,
        "langfuse": _probe_langfuse(),
        "stub_txt": {
            "path": str(STUB_TXT.relative_to(_ROOT)).replace("\\", "/"),
            "chars": len(stub_text),
            "paragraph_units": _paragraph_units(stub_text),
            "chunk_strategy": stub_strategy,
            "chunk_text_count": len(stub_chunks),
            "coverage_on_refusal_answer": {
                "units_read": stub_cov.units_read,
                "units_total": stub_cov.units_total,
            },
            "has_requisites_bank": "BY00UNBS" in stub_text and "БИК" in stub_text,
        },
        "real_docx_parser": {
            "path": str(docx_path.relative_to(_ROOT)).replace("\\", "/"),
            "bytes": len(docx_bytes),
            "extracted_chars": len(extracted),
            "paragraph_units": _paragraph_units(extracted),
            "chunk_strategy": docx_strategy,
            "chunk_text_count": len(docx_chunks),
            "coverage_on_refusal_answer": {
                "units_read": docx_cov.units_read,
                "units_total": docx_cov.units_total,
            },
            "has_requisites_bank": "BY00UNBS" in extracted and "UNBSBY2X" in extracted,
            "table_cells_in_extract": "Заказчик ООО «Ромашка»" in extracted,
        },
        "refusal_path_audit": {
            "i2_gate": "selectors.decide_after_worker → honest_refusal when grounding=required and no verbatim findings",
            "grounded_answer_policy": "domain/policies/grounded_answer.py decide → refusal",
            "ftl_key": "grounding_required_no_evidence (locales/ru.ftl)",
            "coverage_metric": "coverage_read_units / evidence_measure.coverage_from_answer (units = paragraphs in source)",
            "note": (
                "«5 из 87» is units_read/units_total from the reader's measurement of the "
                "answer against source paragraphs — not pages and not OCR chunks."
            ),
        },
    }
    out = REPRO_DIR / "n3_pipeline_compare.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {out}", file=sys.stderr)
    print(f"wrote {docx_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
