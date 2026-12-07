# src/palatium_ai/infrastructure/parsing/document_parser.py

"""DocumentParserPort adapters: plain text, PDF, DOCX, XLSX, PPTX, HTML.

Parsing is the first place hostile bytes are interpreted, so every adapter:

* runs its third-party library in a worker thread — the libraries are synchronous
  and CPU-bound, and a blocking call inside ``async def`` stalls the whole graph
  (050);
* converts driver exceptions into :class:`DocumentParseError` so a corrupt file
  never leaks a ``PdfReadError``/``BadZipFile`` past the infrastructure boundary;
* refuses to guess: an encrypted PDF is rejected instead of being brute-forced;
* records ``truncated`` when a cap is hit rather than dropping text silently (065).

A note on page numbers: PDFs have real pages, so citations map to them. DOCX and
plain text have no pagination primitive, so everything is reported as page 1 —
inventing page numbers would produce citations that cannot be verified.
"""

from __future__ import annotations

import asyncio

from io import BytesIO
from typing import TYPE_CHECKING, Any, ClassVar

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.ports.document_parser import (
    DocumentParseError,
    DocumentParserPort,
    ParsedDocument,
    ParsedPage,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

# Per-page driver failures that mean "this page is unreadable", not "abort the file".
_PAGE_ERRORS: tuple[type[Exception], ...] = (
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    RecursionError,
)

# Encodings tried in order for text-ish uploads. cp1251 covers Russian CSVs from
# Windows tooling, which is the common real-world case in this deployment.
_TEXT_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1251")


def _truncate_at_word(text: str, max_chars: int) -> str:
    """Prefer a whitespace cut so char caps do not end mid-token."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    piece = text[:max_chars]
    space = piece.rfind(" ")
    if space > max_chars // 2:
        return piece[:space].rstrip()
    return piece.rstrip()


def decode_text(data: bytes, *, kind: str) -> str:
    """Decode bytes with the first encoding that succeeds; never raise on bad bytes.

    The last-resort ``errors="replace"`` is lossy: U+FFFD replaces bytes the guess
    could not read, so the text handed to the model may not match the file. It is
    still better than failing an upload outright, but every fallback is counted —
    a non-zero ``palatium_utf8_decode_failures_total`` means a real encoding defect
    (mojibake / broken OCR) that must be visible, not silently swallowed (040).
    """
    for encoding in _TEXT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    agent_metrics.record_utf8_decode_failure(kind=kind)
    return data.decode("utf-8", errors="replace")


class PlainTextParser:
    """Parser for text/plain, text/markdown and text/csv."""

    def __init__(self, *, media_types: Iterable[str], max_chars: int) -> None:
        self._media_types = frozenset(media_types)
        self._max_chars = max_chars

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._media_types

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Decode bytes to text; decoding is CPU-only, so it stays on the loop."""
        text = decode_text(data, kind="text")
        truncated = len(text) > self._max_chars
        body = text if not truncated else _truncate_at_word(text, self._max_chars)
        return ParsedDocument(
            pages=(ParsedPage(number=1, text=body),),
            truncated=truncated,
            extraction_source="text_layer",
        )


class PdfParser:
    """Parser for ``application/pdf`` backed by pypdf."""

    _MEDIA_TYPES: ClassVar[frozenset[str]] = frozenset({"application/pdf"})

    def __init__(self, *, max_chars: int, max_pages: int) -> None:
        self._max_chars = max_chars
        self._max_pages = max_pages

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._MEDIA_TYPES

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Extract text per page in a worker thread."""
        return await asyncio.to_thread(self._parse_sync, data)

    def _parse_sync(self, data: bytes) -> ParsedDocument:
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError as exc:  # pragma: no cover - install-dependent
            msg = "pypdf is required to parse PDFs; install it with `uv sync --frozen --extra attachments`"
            raise DocumentParseError(msg) from exc

        try:
            reader = PdfReader(BytesIO(data))
        except (PdfReadError, ValueError, OSError) as exc:
            raise DocumentParseError("pdf is corrupt or not a pdf") from exc

        if reader.is_encrypted:
            # Guessing passwords on attacker-supplied input is not a supported flow.
            raise DocumentParseError("pdf is encrypted; decryption is not supported")

        pages: list[ParsedPage] = []
        truncated = False
        total_chars = 0
        for index, page in enumerate(reader.pages, start=1):
            if index > self._max_pages:
                truncated = True
                break
            text = self._extract_page_text(page)
            budget = self._max_chars - total_chars
            if len(text) > budget:
                text = _truncate_at_word(text, max(0, budget))
                truncated = True
            total_chars += len(text)
            pages.append(ParsedPage(number=index, text=text))
            if total_chars >= self._max_chars:
                truncated = True
                break
        return ParsedDocument(
            pages=tuple(pages),
            truncated=truncated,
            extraction_source="text_layer",
        )

    @staticmethod
    def _extract_page_text(page: Any) -> str:
        """One hostile page must not abort the whole document."""
        try:
            return str(page.extract_text() or "")
        except _PAGE_ERRORS:
            return ""


def _distinct_row_cells(cells: Iterable[Any]) -> list[Any]:
    """One entry per merged region of a table row.

    ``_Row.cells`` repeats the *same* cell once for every grid column a merge
    spans, so a merged header was emitted N times ("филиал СЭД филиал СЭД …"):
    duplicated facts in the prompt and in the answer the user reads (055).
    Dedupe by the cell's XML element, not by its text — two genuinely separate
    cells are allowed to hold the same words.
    """
    seen: set[int] = set()
    distinct: list[Any] = []
    for cell in cells:
        marker = id(cell._tc)
        if marker in seen:
            continue
        seen.add(marker)
        distinct.append(cell)
    return distinct


def _cell_text(cell: Any) -> str:
    """Visible text of a table cell, preserving field results and inline controls.

    ``Cell.text`` joins the cell's paragraphs with ``Paragraph.text``, so the same
    values the paragraph reader now sees (``fldSimple``, inline ``w:sdt``) would still be
    dropped inside a table. Paragraphs keep their own line breaks — a two-line address
    in one cell must not be glued to the next cell.
    """
    return "\n".join(_paragraph_text(paragraph) for paragraph in cell.paragraphs)


def _table_row_text(row: Any) -> str:
    """Tab-separated visible text of one row, merged cells counted once."""
    return "\t".join(_cell_text(cell) for cell in _distinct_row_cells(row.cells) if _cell_text(cell).strip())


#: WordprocessingML namespace, spelled out so the docx adapter imports no extra module:
#: python-docx is an optional extra and this file must stay importable without it.
_W_NS: str = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_R: str = f"{{{_W_NS}}}r"
_W_T: str = f"{{{_W_NS}}}t"
_W_TAB: str = f"{{{_W_NS}}}tab"
_W_BR: str = f"{{{_W_NS}}}br"
_W_CR: str = f"{{{_W_NS}}}cr"
_W_NO_BREAK_HYPHEN: str = f"{{{_W_NS}}}noBreakHyphen"
_W_P: str = f"{{{_W_NS}}}p"
_W_TBL: str = f"{{{_W_NS}}}tbl"
_W_SDT: str = f"{{{_W_NS}}}sdt"
_W_SDT_CONTENT: str = f"{{{_W_NS}}}sdtContent"
_W_TYPE: str = f"{{{_W_NS}}}type"


def _run_text(run: Any) -> str:
    """Visible text of one ``w:r`` — the same rules python-docx ``Run.text`` applies."""
    parts: list[str] = []
    for child in run:
        tag = child.tag
        if tag == _W_T:
            parts.append(child.text or "")
        elif tag == _W_TAB:
            parts.append("\t")
        elif tag in (_W_BR, _W_CR):
            parts.append("\n")
        elif tag == _W_NO_BREAK_HYPHEN:
            parts.append("\u2011")
    return "".join(parts)


def _paragraph_text(paragraph: Any) -> str:
    """Paragraph text including field results and inline content controls.

    ``Paragraph.text`` joins only direct ``w:r``/``w:hyperlink`` children, so a value
    rendered by a ``fldSimple`` form field or by an inline ``w:sdt`` content control
    never reached the parser. Runs are still rendered with the ``Run.text`` rules
    (tabs and line breaks kept as separators the extractors rely on), and tracked
    deletions stay excluded because they carry ``w:delText``, not ``w:t``.
    """
    return "".join(_run_text(run) for run in paragraph._element.iter(_W_R))


def _container_blocks(container: Any) -> list[str]:
    """Visible blocks of a header/footer definition (paragraphs + table rows)."""
    blocks = [_paragraph_text(paragraph) for paragraph in container.paragraphs]
    blocks.extend(_table_row_text(row) for table in container.tables for row in table.rows)
    return [block for block in blocks if block.strip()]


def _iter_block_elements(container: Any) -> Any:
    """Yield block-level body children in document order, descending into ``w:sdt``.

    A content control wraps its blocks in ``w:sdtContent``; emitting the children there
    at the position of the control is what keeps a form value next to the paragraph
    that introduces it. A nested control recurses the same way.
    """
    for child in container.iterchildren():
        if child.tag == _W_SDT:
            content = child.find(_W_SDT_CONTENT)
            if content is not None:
                yield from _iter_block_elements(content)
            continue
        yield child


def _body_blocks(document: Any) -> list[str]:
    """Body text in the order the document actually reads.

    ``document.paragraphs`` and ``document.tables`` are two independent views, so their
    concatenation put every table after every paragraph — an invoice whose table sits
    between «Основание:» and «Итого:» was read out of order, and a value could be torn
    from the label that introduces it. The body's child elements are the canonical
    sequence, so they are walked once, in order.
    """
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    blocks: list[str] = []
    for element in _iter_block_elements(document.element.body):
        if element.tag == _W_P:
            blocks.append(_paragraph_text(Paragraph(element, document)))
        elif element.tag == _W_TBL:
            blocks.extend(_table_row_text(row) for row in Table(element, document).rows)
    return blocks


def _header_footer_blocks(document: Any, *, footer: bool) -> list[str]:
    """Header (or footer) text of every section, prefixed with the part it came from.

    Requisites — invoice number and date, a bank name, «Исх. № …» — are routinely put
    in the page header/footer, and ``document.paragraphs``/``document.tables`` only
    walk the body, so those values were invisible to the agent. A header/footer that
    inherits from the previous section has no definition of its own; reading it would
    *create* one, so the defining section is the only one that emits the text.
    """
    label = "Нижний колонтитул" if footer else "Верхний колонтитул"
    seen_parts: set[str] = set()
    blocks: list[str] = []
    for section in document.sections:
        containers = (
            (section.footer, section.first_page_footer, section.even_page_footer)
            if footer
            else (section.header, section.first_page_header, section.even_page_header)
        )
        for container in containers:
            if container.is_linked_to_previous:
                continue
            part_name = str(container.part.partname)
            if part_name in seen_parts:
                continue
            seen_parts.add(part_name)
            blocks.extend(f"{label}: {block}" for block in _container_blocks(container))
    return blocks


class DocxParser:
    """Parser for ``.docx`` backed by python-docx (body, headers, footers, notes)."""

    _MEDIA_TYPES: ClassVar[frozenset[str]] = frozenset(
        {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    )

    #: A ``.docx`` is a zip, and the intake cap bounds the *compressed* size — a
    #: few hundred KB of deflate can inflate to gigabytes of XML. UTF-8 needs at
    #: most 4 bytes per character, so an archive declaring more uncompressed bytes
    #: than the parser could ever turn into characters is a bomb, not a document.
    _MAX_UNCOMPRESSED_BYTES_PER_CHAR: ClassVar[int] = 4
    #: The only entry python-docx turns into paragraphs and table cells.
    _TEXT_PART: ClassVar[str] = "word/document.xml"
    #: Auxiliary text parts this adapter also reads: notes, and header/footer parts.
    _TEXT_PART_PREFIXES: ClassVar[tuple[str, ...]] = ("word/header", "word/footer")
    _NOTE_PARTS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("word/footnotes.xml", "Сноска"),
        ("word/endnotes.xml", "Концевая сноска"),
    )
    #: Note records that only hold the separator rule / continuation notice.
    _NOTE_SKIP_TYPES: ClassVar[frozenset[str]] = frozenset({"separator", "continuationSeparator", "continuationNotice"})
    #: Realistic deflate on document XML peaks around 10x; 100x is a bomb.
    _MAX_COMPRESSION_RATIO: ClassVar[int] = 100

    def __init__(self, *, max_chars: int) -> None:
        self._max_chars = max_chars

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._MEDIA_TYPES

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Extract text in a worker thread."""
        return await asyncio.to_thread(self._parse_sync, data)

    def _parse_sync(self, data: bytes) -> ParsedDocument:
        from zipfile import BadZipFile

        try:
            from docx import Document
            from docx.opc.exceptions import PackageNotFoundError
        except ImportError as exc:  # pragma: no cover - install-dependent
            msg = "python-docx is required to parse .docx; install it with `uv sync --frozen --extra attachments`"
            raise DocumentParseError(msg) from exc

        # The zip directory is read first so a decompression bomb is refused
        # before python-docx materialises any XML (020).
        self._assert_archive_within_budget(data)

        try:
            document = Document(BytesIO(data))
        except (PackageNotFoundError, BadZipFile, KeyError, ValueError, OSError) as exc:
            raise DocumentParseError("docx is corrupt or not a docx package") from exc

        body = _body_blocks(document)
        header = _header_footer_blocks(document, footer=False)
        trailing = [*_header_footer_blocks(document, footer=True), *self._note_blocks(data)]
        # Ancillary text is short and carries requisites, so it is reserved before the
        # body is capped: a long contract must not lose its invoice number in a footer.
        trailing_text = "\n".join(trailing)
        reserve = min(len(trailing_text) + (1 if trailing_text else 0), self._max_chars)
        body_text = "\n".join(block for block in body if block.strip())
        body_cap = max(0, self._max_chars - reserve)
        truncated = len(body_text) > body_cap
        body_text = body_text[:body_cap]
        text = "\n".join(part for part in (*header, body_text, trailing_text) if part)
        truncated = truncated or len(text) > self._max_chars
        return ParsedDocument(
            pages=(ParsedPage(number=1, text=text[: self._max_chars]),),
            truncated=truncated,
            extraction_source="text_layer",
        )

    def _note_blocks(self, data: bytes) -> list[str]:
        """Footnote/endnote text, which lives outside ``word/document.xml``.

        python-docx exposes no notes API: the parts are read straight from the zip.
        Separator/continuation records carry no user text and are skipped. Notes are
        auxiliary — a malformed notes part must not hide a body that already parsed.
        """
        from zipfile import BadZipFile, ZipFile

        try:
            import lxml.etree as etree  # pyright: ignore[reportMissingImports]
        except ImportError:  # pragma: no cover - install-dependent
            return []

        blocks: list[str] = []
        try:
            with ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
                for part, label in self._NOTE_PARTS:
                    if part not in names:
                        continue
                    root = etree.fromstring(archive.read(part))
                    for note in root:
                        if (note.get(_W_TYPE) or "").strip() in self._NOTE_SKIP_TYPES:
                            continue
                        text = " ".join((node.text or "").strip() for node in note.iter(_W_T) if (node.text or "").strip())
                        if text:
                            blocks.append(f"{label}: {text}")
        except BadZipFile, OSError, etree.XMLSyntaxError:
            return blocks
        return blocks

    def _assert_archive_within_budget(self, data: bytes) -> None:
        """Refuse a decompression bomb before python-docx materialises any XML.

        Two independent bounds, because the intake cap only sees the *compressed*
        bytes: the text part must fit the character budget, and the archive as a
        whole must not inflate past a realistic deflate ratio. The ratio bound
        leaves room for the boilerplate every docx carries (styles, theme, fonts),
        which a fixed absolute limit would reject for large text budgets.
        """
        from zipfile import BadZipFile, ZipFile

        text_budget = self._max_chars * self._MAX_UNCOMPRESSED_BYTES_PER_CHAR
        total_budget = max(len(data) * self._MAX_COMPRESSION_RATIO, text_budget)
        try:
            with ZipFile(BytesIO(data)) as archive:
                total = 0
                for info in archive.infolist():
                    total += info.file_size
                    if total > total_budget:
                        msg = "docx expands beyond the configured parse budget"
                        raise DocumentParseError(msg)
                    name = info.filename.replace("\\", "/")
                    is_note_part = any(name == part for part, _label in self._NOTE_PARTS)
                    is_text_part = name == self._TEXT_PART or name.startswith(self._TEXT_PART_PREFIXES) or is_note_part
                    if is_text_part and info.file_size > text_budget:
                        msg = "docx text part exceeds the configured parse budget"
                        raise DocumentParseError(msg)
        except BadZipFile as exc:
            raise DocumentParseError("docx is corrupt or not a docx package") from exc


class XlsxParser:
    """Parser for ``.xlsx`` backed by openpyxl (one :class:`ParsedPage` per sheet)."""

    _MEDIA_TYPES: ClassVar[frozenset[str]] = frozenset({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
    _MAX_UNCOMPRESSED_BYTES_PER_CHAR: ClassVar[int] = 4
    _MAX_COMPRESSION_RATIO: ClassVar[int] = 100
    #: Parts openpyxl materialises into cell text during read.
    _TEXT_PART_PREFIXES: ClassVar[tuple[str, ...]] = ("xl/worksheets/", "xl/sharedStrings.xml")

    def __init__(self, *, max_chars: int, max_pages: int) -> None:
        self._max_chars = max_chars
        self._max_pages = max_pages

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._MEDIA_TYPES

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Extract sheet text in a worker thread."""
        return await asyncio.to_thread(self._parse_sync, data)

    def _parse_sync(self, data: bytes) -> ParsedDocument:
        from zipfile import BadZipFile

        try:
            from openpyxl import load_workbook
            from openpyxl.utils.exceptions import InvalidFileException
        except ImportError as exc:  # pragma: no cover - install-dependent
            msg = "openpyxl is required to parse .xlsx; install it with `uv sync --frozen --extra attachments`"
            raise DocumentParseError(msg) from exc

        self._assert_archive_within_budget(data)

        try:
            workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
        except (InvalidFileException, BadZipFile, KeyError, ValueError, OSError) as exc:
            raise DocumentParseError("xlsx is corrupt or not an xlsx package") from exc

        pages: list[ParsedPage] = []
        truncated = False
        total_chars = 0
        for sheet_index, sheet_name in enumerate(workbook.sheetnames, start=1):
            if sheet_index > self._max_pages:
                truncated = True
                break
            sheet = workbook[sheet_name]
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells = [str(cell) if cell is not None else "" for cell in row]
                line = "\t".join(cells).strip()
                if line:
                    rows.append(line)
            body = "\n".join(rows)
            header = f"Sheet: {sheet_name}\n" if sheet_name else ""
            text = f"{header}{body}".strip()
            budget = self._max_chars - total_chars
            if len(text) > budget:
                text = text[: max(0, budget)]
                truncated = True
            total_chars += len(text)
            pages.append(ParsedPage(number=sheet_index, text=text))
            if total_chars >= self._max_chars:
                truncated = True
                break
        workbook.close()
        if not pages:
            pages.append(ParsedPage(number=1, text=""))
        return ParsedDocument(
            pages=tuple(pages),
            truncated=truncated,
            extraction_source="text_layer",
        )

    def _assert_archive_within_budget(self, data: bytes) -> None:
        from zipfile import BadZipFile, ZipFile

        text_budget = self._max_chars * self._MAX_UNCOMPRESSED_BYTES_PER_CHAR
        total_budget = max(len(data) * self._MAX_COMPRESSION_RATIO, text_budget)
        try:
            with ZipFile(BytesIO(data)) as archive:
                total = 0
                for info in archive.infolist():
                    total += info.file_size
                    if total > total_budget:
                        msg = "xlsx expands beyond the configured parse budget"
                        raise DocumentParseError(msg)
                    name = info.filename.replace("\\", "/")
                    if any(name.startswith(prefix) for prefix in self._TEXT_PART_PREFIXES) and info.file_size > text_budget:
                        msg = "xlsx text part exceeds the configured parse budget"
                        raise DocumentParseError(msg)
        except BadZipFile as exc:
            raise DocumentParseError("xlsx is corrupt or not an xlsx package") from exc


class PptxParser:
    """Parser for ``.pptx`` via OOXML zip + lxml (one :class:`ParsedPage` per slide).

    Avoids ``python-pptx`` so the attachments extra stays on already-pinned ``lxml``.
    """

    _MEDIA_TYPES: ClassVar[frozenset[str]] = frozenset(
        {"application/vnd.openxmlformats-officedocument.presentationml.presentation"}
    )
    _MAX_UNCOMPRESSED_BYTES_PER_CHAR: ClassVar[int] = 4
    _MAX_COMPRESSION_RATIO: ClassVar[int] = 100
    _SLIDE_PREFIX: ClassVar[str] = "ppt/slides/slide"

    def __init__(self, *, max_chars: int, max_pages: int) -> None:
        self._max_chars = max_chars
        self._max_pages = max_pages

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._MEDIA_TYPES

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Extract slide text in a worker thread."""
        return await asyncio.to_thread(self._parse_sync, data)

    def _parse_sync(self, data: bytes) -> ParsedDocument:
        from zipfile import BadZipFile, ZipFile

        try:
            import lxml.etree as etree  # pyright: ignore[reportMissingImports]
        except ImportError as exc:  # pragma: no cover - install-dependent
            msg = "lxml is required to parse .pptx; install it with `uv sync --frozen --extra attachments`"
            raise DocumentParseError(msg) from exc

        self._assert_archive_within_budget(data)

        try:
            with ZipFile(BytesIO(data)) as archive:
                slide_names = sorted(
                    name
                    for name in archive.namelist()
                    if name.replace("\\", "/").startswith(self._SLIDE_PREFIX) and name.replace("\\", "/").endswith(".xml")
                )
                pages: list[ParsedPage] = []
                truncated = False
                total_chars = 0
                for slide_index, slide_name in enumerate(slide_names, start=1):
                    if slide_index > self._max_pages:
                        truncated = True
                        break
                    raw = archive.read(slide_name)
                    root = etree.fromstring(raw)
                    texts = [
                        (node.text or "").strip() for node in root.xpath("//*[local-name()='t']") if (node.text or "").strip()
                    ]
                    body = "\n".join(texts)
                    budget = self._max_chars - total_chars
                    if len(body) > budget:
                        body = body[: max(0, budget)]
                        truncated = True
                    total_chars += len(body)
                    pages.append(ParsedPage(number=slide_index, text=body))
                    if total_chars >= self._max_chars:
                        truncated = True
                        break
        except BadZipFile as exc:
            raise DocumentParseError("pptx is corrupt or not a pptx package") from exc
        except etree.XMLSyntaxError as exc:
            raise DocumentParseError("pptx slide XML is corrupt") from exc

        if not pages:
            pages.append(ParsedPage(number=1, text=""))
        return ParsedDocument(
            pages=tuple(pages),
            truncated=truncated,
            extraction_source="text_layer",
        )

    def _assert_archive_within_budget(self, data: bytes) -> None:
        from zipfile import BadZipFile, ZipFile

        text_budget = self._max_chars * self._MAX_UNCOMPRESSED_BYTES_PER_CHAR
        total_budget = max(len(data) * self._MAX_COMPRESSION_RATIO, text_budget)
        try:
            with ZipFile(BytesIO(data)) as archive:
                total = 0
                for info in archive.infolist():
                    total += info.file_size
                    if total > total_budget:
                        msg = "pptx expands beyond the configured parse budget"
                        raise DocumentParseError(msg)
                    name = info.filename.replace("\\", "/")
                    if name.startswith(self._SLIDE_PREFIX) and info.file_size > text_budget:
                        msg = "pptx slide part exceeds the configured parse budget"
                        raise DocumentParseError(msg)
        except BadZipFile as exc:
            raise DocumentParseError("pptx is corrupt or not a pptx package") from exc


class HtmlParser:
    """Parser for ``text/html``: strip scripts/styles, emit visible text (G07)."""

    _MEDIA_TYPES: ClassVar[frozenset[str]] = frozenset({"text/html"})
    _DROP_TAGS: ClassVar[frozenset[str]] = frozenset({"script", "style", "noscript", "template", "iframe", "object", "embed"})

    def __init__(self, *, max_chars: int) -> None:
        self._max_chars = max_chars

    def supports(self, mime_type: str) -> bool:
        """Whether this parser handles the media type."""
        return mime_type in self._MEDIA_TYPES

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Extract visible text in a worker thread."""
        return await asyncio.to_thread(self._parse_sync, data)

    def _parse_sync(self, data: bytes) -> ParsedDocument:
        try:
            import lxml.etree as etree  # pyright: ignore[reportMissingImports]
            import lxml.html as lxml_html  # pyright: ignore[reportMissingImports]
        except ImportError as exc:  # pragma: no cover - install-dependent
            msg = "lxml is required to parse HTML; install it with `uv sync --frozen --extra attachments`"
            raise DocumentParseError(msg) from exc

        try:
            document = lxml_html.fromstring(decode_text(data, kind="html"))
        except (TypeError, ValueError, etree.ParserError) as exc:
            raise DocumentParseError("html is corrupt or not parseable") from exc

        to_drop = []
        for element in document.iter():
            if not isinstance(element.tag, str):
                continue
            local = element.tag.lower().rsplit("}", 1)[-1]
            if local in self._DROP_TAGS:
                to_drop.append(element)
        for element in to_drop:
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)

        text = " ".join(document.text_content().split())
        truncated = len(text) > self._max_chars
        return ParsedDocument(
            pages=(ParsedPage(number=1, text=text[: self._max_chars]),),
            truncated=truncated,
            extraction_source="text_layer",
        )


class CompositeDocumentParser:
    """Dispatches to the first parser that supports the media type."""

    def __init__(self, parsers: Iterable[DocumentParserPort]) -> None:
        self._parsers: tuple[DocumentParserPort, ...] = tuple(parsers)

    def supports(self, mime_type: str) -> bool:
        """Whether any configured parser handles the media type."""
        return any(parser.supports(mime_type) for parser in self._parsers)

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        """Parse with the matching parser; unsupported media types fail closed."""
        for parser in self._parsers:
            if parser.supports(mime_type):
                return await parser.parse(data, mime_type=mime_type, filename=filename)
        msg = f"unsupported media type for parsing: {mime_type}"
        raise DocumentParseError(msg)
