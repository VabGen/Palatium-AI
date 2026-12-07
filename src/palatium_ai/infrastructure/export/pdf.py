# src/palatium_ai/infrastructure/export/pdf.py

"""PDF-рендер ContentDocument (с поддержкой Unicode)."""

from __future__ import annotations

from io import BytesIO

from fpdf import FPDF
from structlog import get_logger

from palatium_ai.domain.content import (
    NESTED_ITEM_PREFIX,
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentDocument,
    DividerBlock,
    FormulaBlock,
    HeadingBlock,
    KeyValueBlock,
    ListBlock,
    ParagraphBlock,
    StepsBlock,
    TableBlock,
    WidgetBlock,
)
from palatium_ai.infrastructure.export.charts import (
    CHART_PIXEL_HEIGHT,
    CHART_PIXEL_WIDTH,
    render_chart_png,
)
from palatium_ai.infrastructure.export.fonts import unicode_font_path

logger = get_logger(__name__)

#: Фон врезки по тону — тот важный случай ответа не должен теряться в прозе.
_CALLOUT_FILL = {
    "info": (238, 242, 255),
    "success": (235, 251, 238),
    "warning": (255, 244, 230),
    "danger": (255, 240, 240),
}
_TABLE_HEADER_FILL = (241, 243, 245)
_TABLE_ZEBRA_FILL = (250, 251, 252)
_CODE_FILL = (243, 244, 246)
_HEADING_RGB = (30, 41, 59)
_FOOTER_RGB = (110, 118, 129)


class _AnswerPdf(FPDF):
    """PDF ответа: нумерация страниц в подвале (распечатанный ответ не «плывёт»)."""

    footer_font: str = "Helvetica"

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(self.footer_font, size=8)
        self.set_text_color(*_FOOTER_RGB)
        self.cell(0, 8, f"{self.page_no()} / {{nb}}", align="R")
        self.set_text_color(0, 0, 0)


class ContentDocumentPdfExporter:
    """Компилирует typed blocks в PDF bytes с поддержкой Unicode."""

    def export(self, document: ContentDocument) -> bytes:
        """Сериализует ContentDocument в PDF (Unicode-шрифт)."""
        pdf = _AnswerPdf()
        pdf.set_auto_page_break(auto=True, margin=16)
        pdf.alias_nb_pages()
        pdf.add_page()

        font_name = _register_unicode_font(pdf)
        pdf.footer_font = font_name
        pdf.set_font(font_name, size=12)

        if document.title:
            pdf.set_font(font_name, style="B", size=18)
            _write(pdf, document.title, line_height=10)
            pdf.ln(4)
            pdf.set_font(font_name, size=12)

        for block in document.blocks:
            _render_block(pdf, font_name, block)

        pdf.set_font(font_name, size=9)
        pdf.set_text_color(100, 100, 100)
        pdf.ln(6)
        _write(
            pdf,
            f"locale={document.locale} · confidence={document.meta.confidence:.2f}",
            line_height=5,
        )

        out = pdf.output()
        return bytes(out) if isinstance(out, (bytes, bytearray)) else str(out).encode("latin-1")


def _write(pdf: FPDF, text: str, *, line_height: float = 6) -> None:
    """Пишет абзац с возвратом к левому краю."""
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, line_height, text, new_x="LMARGIN", new_y="NEXT")


def _render_block(pdf: FPDF, font_name: str, block: object) -> None:
    """Диспетчер блоков PDF."""
    handlers = (
        _render_heading,
        _render_paragraph,
        _render_list,
        _render_table,
        _render_callout,
        _render_code,
        _render_formula,
        _render_kv,
        _render_steps,
        _render_chart,
        _render_divider,
        _render_widget,
    )
    for handler in handlers:
        if handler(pdf, font_name, block):
            return


def _render_heading(pdf: FPDF, font_name: str, block: object) -> bool:
    if not isinstance(block, HeadingBlock):
        return False
    size = {1: 16, 2: 14, 3: 12}[block.level]
    pdf.set_font(font_name, style="B", size=size)
    pdf.set_text_color(*_HEADING_RGB)
    _write(pdf, block.text, line_height=8)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(2)
    pdf.set_font(font_name, size=12)
    return True


def _render_paragraph(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, ParagraphBlock):
        return False
    _write(pdf, block.text)
    pdf.ln(2)
    return True


def _render_list(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, ListBlock):
        return False
    for index, item in enumerate(block.items, start=1):
        prefix = f"{index}." if block.style == "ordered" else "-"
        emphasis = f"{item.emphasis} - " if item.emphasis else ""
        # Nested rows carry their level as a text prefix; printing it behind the
        # bullet doubles the marker ("- · пункт").
        if item.text.startswith(NESTED_ITEM_PREFIX):
            _write(pdf, f"    - {emphasis}{item.text[len(NESTED_ITEM_PREFIX) :]}")
            continue
        _write(pdf, f"{prefix} {emphasis}{item.text}")
    pdf.ln(2)
    return True


def _render_table(pdf: FPDF, font_name: str, block: object) -> bool:
    if not isinstance(block, TableBlock):
        return False
    col_w = pdf.epw / max(len(block.columns), 1)
    pdf.set_font(font_name, style="B", size=11)
    pdf.set_fill_color(*_TABLE_HEADER_FILL)
    pdf.set_x(pdf.l_margin)
    for col in block.columns:
        pdf.cell(col_w, 8, col[:40], border=1, fill=True)
    pdf.ln()
    pdf.set_font(font_name, size=10)
    for row_index, row in enumerate(block.rows, start=1):
        pdf.set_fill_color(*(_TABLE_ZEBRA_FILL if row_index % 2 == 0 else (255, 255, 255)))
        pdf.set_x(pdf.l_margin)
        for cell in row:
            pdf.cell(col_w, 8, str(cell)[:40], border=1, fill=True)
        pdf.ln()
    pdf.ln(2)
    pdf.set_font(font_name, size=12)
    return True


def _render_callout(pdf: FPDF, font_name: str, block: object) -> bool:
    if not isinstance(block, CalloutBlock):
        return False
    title = f"[{block.tone}] {block.title}: " if block.title else f"[{block.tone}] "
    pdf.set_font(font_name, style="B", size=11)
    pdf.set_fill_color(*_CALLOUT_FILL.get(block.tone, _CALLOUT_FILL["info"]))
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, 6, title + block.body, fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_fill_color(255, 255, 255)
    pdf.set_font(font_name, size=12)
    pdf.ln(2)
    return True


def _render_code(pdf: FPDF, font_name: str, block: object) -> bool:
    if not isinstance(block, CodeBlock):
        return False
    pdf.set_font(font_name, size=9)
    pdf.set_fill_color(*_CODE_FILL)
    label = f"{block.filename} ({block.language})" if block.filename else block.language
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, 5, f"[{label}]\n{block.content}", fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_fill_color(255, 255, 255)
    pdf.set_font(font_name, size=12)
    pdf.ln(2)
    return True


def _render_formula(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, FormulaBlock):
        return False
    _write(pdf, f"Formula: {block.latex}")
    pdf.ln(2)
    return True


def _render_kv(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, KeyValueBlock):
        return False
    for item in block.items:
        _write(pdf, f"{item.label}: {item.value}")
    pdf.ln(2)
    return True


def _render_steps(pdf: FPDF, font_name: str, block: object) -> bool:
    if not isinstance(block, StepsBlock):
        return False
    for index, item in enumerate(block.items, start=1):
        pdf.set_font(font_name, style="B", size=12)
        # Status is optional: printing the empty one as "(None)" would invent a
        # state in the exported document.
        suffix = f" ({item.status})" if item.status else ""
        _write(pdf, f"{index}. {item.title}{suffix}")
        pdf.set_font(font_name, size=11)
        _write(pdf, item.body)
        pdf.ln(1)
    pdf.set_font(font_name, size=12)
    pdf.ln(2)
    return True


def _render_chart(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, ChartBlock):
        return False
    image = render_chart_png(block)
    if image is not None:
        _place_chart_image(pdf, image)
        return True
    _write_chart_data(pdf, block)
    return True


def _place_chart_image(pdf: FPDF, image: bytes) -> None:
    """Ставит PNG графика на всю полезную ширину (с переносом страницы при нехватке места)."""
    width = pdf.epw
    height = width * CHART_PIXEL_HEIGHT / CHART_PIXEL_WIDTH
    if pdf.get_y() + height + 8 > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.image(BytesIO(image), x=pdf.l_margin, w=width)
    pdf.ln(4)


def _write_chart_data(pdf: FPDF, block: ChartBlock) -> None:
    """Текстовый дамп графика: если картинка невозможна, данные всё равно печатаются."""
    title = block.title or "Chart"
    labels = ", ".join(block.labels)
    _write(pdf, f"{title} [{block.kind}]: {labels}")
    for series in block.series:
        values = ", ".join(str(v) for v in series.values)
        _write(pdf, f"  {series.name}: {values}")
    pdf.ln(2)


def _render_divider(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, DividerBlock):
        return False
    pdf.ln(2)
    pdf.set_x(pdf.l_margin)
    pdf.cell(0, 0, "", border="T")
    pdf.ln(4)
    return True


def _render_widget(pdf: FPDF, font_name: str, block: object) -> bool:
    _ = font_name
    if not isinstance(block, WidgetBlock):
        return False
    _write(pdf, f"Widget {block.kind}: {block.title or block.ref_id}")
    pdf.ln(2)
    return True


# ---- Шрифт ----
def _register_unicode_font(pdf: FPDF) -> str:
    path = unicode_font_path()
    if path is None:
        logger.warning("Unicode font not found. Using Helvetica (Cyrillic will not render).")
        return "Helvetica"
    try:
        pdf.add_font("DocSans", fname=str(path))
        pdf.add_font("DocSans", style="B", fname=str(path))
        logger.debug("Unicode font registered", font_path=str(path))
        return "DocSans"
    except Exception as e:
        logger.error("Failed to register font", error=str(e))
        raise RuntimeError(f"Failed to load font from {path}. Please ensure the font file is valid.") from e
