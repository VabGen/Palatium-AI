# src/palatium_ai/domain/content/code_text.py

r"""Fenced-code text kept verbatim: repair provider slips that hurt readability (055).

The schema-first contract asks the provider for a ``ContentDocument`` JSON, and
``CodeBlock.content`` is user-facing source code. Two failure modes reach the
client as an unreadable one-liner:

1. HTML-escaped quotes (``{"name": "Alice"}`` → ``{&quot;name&quot;: …}``) —
   the client renders a text node, so entities show literally (E2E-05).
2. Collapsed newlines — the model minifies the snippet or double-escapes
   ``\n`` inside the JSON string, so a multi-statement program scrolls
   horizontally as a single line. Partial newlines (a ``def`` line break while
   the body stays glued) must still be repaired — bailing on *any* ``\\n`` left
   comments glued to statements and CSS props spaced on one line.
3. A *lost* escape — the provider consumed the backslash and left the letter:
   ``def f():n    return 1``, ``</head>n<body>``, ``margin: 0;n    color: …``.
   The letter sits exactly where the language cannot continue on the same line
   (``:``/``;``/``)``/``]``/``>`` before it, an indentation or the next tag after
   it). Both shapes occur: the whole snippet collapsed onto one line, and a
   *partial* slip where the provider produced some real breaks and lost the rest
   (``…возрастанию.n`` immediately before a docstring line). The partial form is
   repaired too — bailing on it
   left comments glued to statements and a stray ``n`` at every lost break, the
   reported screenshot. At least two glues must agree: a single ``n`` is ordinary
   code (``int n;``, ``<b>n</b>``, ``x = n    # note``), and a Python repair is
   accepted only when the snippet still parses.

Repairs are structural (language + shape of the string), never phrase lists.
Markup entities (``&lt;``/``&gt;``) stay out of scope: an HTML snippet may
legitimately contain them.
"""

from __future__ import annotations

import ast
import html
import re

#: Quote entities only: a fragment escaped by a provider escapes *every* quote,
#: and quotes are what breaks the JSON payload it was written inside. The optional
#: ``amp;`` prefix covers a provider that escaped an already-escaped fragment.
_QUOTE_ENTITIES = re.compile(
    r"&(?:amp;)?(?:quot|apos|#0*34|#x0*22|#0*39|#x0*27);",
    re.IGNORECASE,
)
#: Any entity reference, used to decide whether a second round remains.
_ANY_ENTITY = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]{1,31}|#\d{1,7}|#x[0-9a-fA-F]{1,6});")
#: Bounded: a provider may escape twice, but never intentionally three times.
_MAX_UNESCAPE_ROUNDS = 2

#: One lost escape is ambiguous (``int n;`` is real code); two agreeing glues are not.
_DROPPED_NEWLINE_MIN = 2
#: ``:``/``;``/``)``/``]`` + ``n`` + indentation, a statement start or a comment.
#: None of these can follow the delimiter on the same line: ``def f():n    x = 1``.
_PY_DROPPED_AFTER_DELIM = re.compile(r"(?<=[:;)\]])n(?=[ \t]{2,}|[A-Za-z_#])")
#: ``name``/``)``/``]`` + ``n`` + ``#`` — a trailing comment glued to its statement.
_PY_DROPPED_BEFORE_COMMENT = re.compile(r"(?<=[A-Za-z0-9_)\]])n(?=#)")
#: Comment prose + ``n`` + indentation + code: a statement cannot continue indented
#: after a bare name on the same line, so the letter is the lost break. A quote
#: counts as code here — a docstring body is closed on its own line.
_PY_DROPPED_PROSE = re.compile(r'(?<=[^\s])n(?=[ \t]{2,}[A-Za-z_"\x27])')
#: Comment prose + ``n`` + indentation + the *next* comment: two comment lines
#: glued on one line. The letter follows a non-identifier character (Cyrillic
#: prose, ``"""``, ``)``): ``x = an  # note`` is a name plus a trailing comment and
#: must stay, so an ASCII identifier before the letter is not a break signal.
_PY_DROPPED_COMMENT = re.compile(r"(?<=[^A-Za-z0-9_\s])n(?=[ \t]{2,}#)")
#: A run of lost escapes: one letter per break, so ``nn`` is the blank line PEP 8
#: keeps between sections. Counted, never a phrase: ``return n`` stays one token.
_PY_DROPPED_RUN = re.compile(r"(?:(?<=[^\s])|(?<=\n))n{2,}(?=[ \t]|#|[A-Za-z_]|\n)")
#: A lost escape that closes the snippet (``print(x)n`` — nothing follows).
_PY_DROPPED_TAIL = re.compile(r"(?<=[\)\]\"'])n$")
#: A letter left beside a break the provider *did* produce: ``…возрастанию.n\n    Args:``
#: (glued to prose before the break) — the break already exists, so the letter is
#: pure residue. An attribute (``obj.n``) matches too, hence the parse check below.
_PY_DROPPED_BEFORE_BREAK = re.compile(r"(?<=[^A-Za-z0-9_\s])n(?=\n)")
#: The same residue split by a real break: the letter closes one line and opens
#: the next (``…return xn\nnx = 1``). One of the two breaks already happened, so
#: the pair collapses into a blank line instead of two letters. Valid pairs
#: (``x = n`` / ``n = 2``) are protected by the parse check.
_PY_DROPPED_PAIR = re.compile(r"(?<=[^\s])n\nn(?=#|[ \t]|[A-Za-z_])")
#: The same residue on the other side: ``\nn    Args:`` / ``\nn# …`` — a line
#: cannot start with an indented identifier or a comment marker after a bare ``n``
#: on the *same* line, so the letter is the break and the break already happened.
_PY_LINE_START_LETTER = re.compile(r'(?<=\n)n(?=\n|#|[ \t]{2,}[A-Za-z_#"\x27])')
#: ``>`` + ``n`` + the next tag (``</head>n<body>``, ``</title>n    <style>``).
_MARKUP_DROPPED_LINE = re.compile(r"(?<=>)n(?=<|[ \t]{2,}<)")
#: ``>`` + ``n`` + indentation — the break that opens an indented block
#: (``<style>n        body {``); the same shape closes it one letter over (CSS).
_MARKUP_DROPPED_AFTER_TAG = re.compile(r"(?<=>)n(?=[ \t]{2,})")
#: ``;``/``{``/``}``/``*``/``/`` + ``n`` + indentation or a closing brace (CSS).
_BRACE_DROPPED_LINE = re.compile(r"(?<=[;{}*/])n(?=[ \t]{2,}|})")
#: Indented closing brace on the same line as its last declaration.
_CLOSING_BRACE = re.compile(r"(?P<before>[^\s])(?P<indent>[ \t]+)\}")

#: Literal backslash-n / backslash-t that survived double JSON escaping.
_LITERAL_ESCAPES = re.compile(r"\\([ntr])")
#: Indent-shaped ``\\n`` + spaces/tab — safe even when other real newlines exist
#: (authored ``print("\\n")`` demos lack trailing indent after the escape).
_LITERAL_INDENT_ESCAPES = re.compile(r"\\n([ \t]{2,}|\t)")
_ESCAPE_MAP = {"n": "\n", "t": "\t", "r": "\r"}

#: Languages where ``><`` soft-breaks are safe (markup, not comparison operators).
_MARKUP_LANGS = frozenset(
    {
        "html",
        "htm",
        "xml",
        "svg",
        "xhtml",
        "vue",
        "jsx",
        "tsx",
        "svelte",
    }
)

#: Fence languages whose snippets can be validated as a Python module.
_PYTHON_LANGS = frozenset({"python", "py", "python3"})

#: ``def foo(...) -> T: body`` jammed on one line (annotation colons allowed).
_PY_DEF_BODY = re.compile(
    r"(?P<header>(?:async\s+)?def\b.+?\))\s*(?P<ret>->\s*[^:]+)?\s*:"
    r"[ \t]+(?P<body>\S)",
)
#: ``class Foo(Bar): body`` without nested type colons in the header.
_PY_CLASS_BODY = re.compile(
    r"(?P<header>class\b[^:\n]+):[ \t]+(?P<body>\S)",
)

#: Minified statement glue — semicolon languages.
_STMT_SEMI = re.compile(r";[ \t]+")

#: Long-line threshold: short authored one-liners stay; collapsed bodies exceed it.
_COLLAPSED_LINE_MIN = 72

#: Python statement keywords that start a new statement after a glued comment.
_PY_STMT_HEAD = (
    r"(?:return|print|raise|pass|break|continue|if|for|while|def|class|import|from|"
    r"await|yield|assert|global|nonlocal|try|with|del)\b"
)
#: ``# comment unique_numbers = …`` / ``# comment return …`` / ``# label:name = …``.
_PY_COMMENT_THEN_CODE = re.compile(
    rf"^(?P<comment>#[^\n]*?)"
    rf"(?:"
    rf"(?P<sp>[ \t]+)(?P<stmt>{_PY_STMT_HEAD}.*)"
    rf"|"
    rf"(?P<sp2>[ \t]+)(?P<assign>[a-zA-Z_]\w*[ \t]*=.*)"
    rf"|"
    rf"(?P<colon>:)(?P<glued>[a-zA-Z_]\w*[ \t]*=.*)"
    rf")$"
)
#: ``]result =`` / ``)print(`` — closing delim jammed into the next statement.
_PY_DELIM_THEN_STMT = re.compile(rf"(?P<delim>[\)\]\"'])(?P<code>(?:{_PY_STMT_HEAD}|[a-zA-Z_]\w*[ \t]*=))")

#: CSS ``prop: value;`` runs on one long line (often inside an HTML ``<style>``).
_CSS_DECLARATION = re.compile(r"[a-zA-Z-]+\s*:\s*[^;{}]+;")


def normalize_code_entities(content: str) -> str:
    """Undo provider HTML escaping in a code snippet; leave real entities alone."""
    result = content
    for _ in range(_MAX_UNESCAPE_ROUNDS):
        if '"' in result or not _QUOTE_ENTITIES.search(result):
            break
        decoded = html.unescape(result)
        if decoded == result:
            break
        result = decoded
        if not _ANY_ENTITY.search(result):
            break
    return result


def _expand_literal_escapes(content: str) -> str:
    r"""Turn leftover ``\n`` / ``\t`` into real control chars.

    Full expand when the snippet has zero real newlines (classic double-JSON).
    Indent-shaped ``\n`` / ``\t`` expand even alongside real newlines — partial
    decode leaves CSS/Python bodies spaced on one line while tags already wrap.
    """
    if not _LITERAL_ESCAPES.search(content):
        return content
    if "\n" not in content:
        return _LITERAL_ESCAPES.sub(lambda m: _ESCAPE_MAP[m.group(1)], content)
    return _LITERAL_INDENT_ESCAPES.sub(lambda m: "\n" + m.group(1), content)


def _dropped_newline_patterns(lang: str, content: str) -> tuple[re.Pattern[str], ...]:
    """Patterns that turn a lost-escape ``n`` back into a line break for ``lang``.

    Only forms the language cannot produce on one line take part, and markup is
    recognised by its own ``>…<`` adjacency rather than by a phrase list.
    """
    if lang in _MARKUP_LANGS or (lang == "text" and content.lstrip().startswith("<!")):
        return (_MARKUP_DROPPED_LINE, _MARKUP_DROPPED_AFTER_TAG, _BRACE_DROPPED_LINE)
    if lang in {"css", "scss", "less"}:
        return (_BRACE_DROPPED_LINE,)
    if lang in _PYTHON_LANGS:
        return (
            _PY_DROPPED_AFTER_DELIM,
            _PY_DROPPED_BEFORE_COMMENT,
            _PY_DROPPED_PROSE,
            _PY_DROPPED_COMMENT,
        )
    if lang in {"javascript", "js", "typescript", "ts", "java", "c", "cpp", "go", "rust"}:
        return (_BRACE_DROPPED_LINE,)
    return ()


def _repair_dropped_newlines(content: str, *, lang: str) -> str:
    """Restore line breaks a provider wrote as a bare letter (its escape lost the slash).

    Two shapes reach us: the whole snippet collapsed onto one line, and a *partial*
    slip where the provider produced some real breaks and lost the rest. Both are
    repaired — bailing on the partial form left a stray ``n`` and glued comments at
    every lost break (the reported screenshot).

    Two agreeing glues are still required, because one letter is ordinary code
    (``int n;``, ``x = n    # note``). For Python the repair is additionally
    validated: it is accepted only when the snippet parses, or when the original
    did not parse either, so a legitimate one-liner never loses a line it never had.

    Markup/CSS stay collapsed-only: ``>n<`` is unambiguous, but a multi-line
    document already carries structure and ``<b>n</b>`` is real markup.
    """
    patterns = _dropped_newline_patterns(lang, content)
    if not patterns:
        return content
    # Overlapping patterns may describe the *same* letter; the threshold counts
    # distinct glue positions, not pattern hits.
    glues = {match.start() for pattern in patterns for match in pattern.finditer(content)}
    if len(glues) < _DROPPED_NEWLINE_MIN:
        return content
    repaired = content
    if lang in _PYTHON_LANGS:
        repaired = _PY_DROPPED_RUN.sub(lambda match: "\n" * len(match.group(0)), repaired)
        repaired = _PY_DROPPED_PAIR.sub("\n\n", repaired)
        repaired = _PY_DROPPED_TAIL.sub("", repaired)
        repaired = _PY_DROPPED_BEFORE_BREAK.sub("", repaired)
        repaired = _PY_LINE_START_LETTER.sub("", repaired)
    for pattern in patterns:
        repaired = pattern.sub("\n", repaired)
    if repaired == content:
        return content
    if lang in _PYTHON_LANGS:
        return repaired if _python_repair_is_readable(content, repaired) else content
    return repaired if "\n" not in content else content


def _python_repair_is_readable(original: str, repaired: str) -> bool:
    """Accept a repair that parses; keep the original when it was valid and broke."""
    if _parses_python(repaired):
        return True
    return not _parses_python(original)


def _parses_python(source: str) -> bool:
    try:
        ast.parse(source)
    except SyntaxError, ValueError:
        return False
    return True


def _soft_break_markup(content: str) -> str:
    """Insert newlines between adjacent tags; also unminify CSS declaration runs."""
    if "<" not in content and "{" not in content:
        return content
    result = content
    # Always split ``><`` — safe with other newlines; idempotent when already broken.
    if "<" in result:
        # Lookahead instead of consuming the gap: the provider's own indentation of
        # the following tag survives, and ``>\\n<`` (already broken) is left alone.
        result = re.sub(r">(?=[ \t]*<)", ">\n", result)
    return _soft_break_css_runs(result)


def _soft_break_css_runs(content: str) -> str:
    """Break long CSS ``{ prop: v; prop: v; }`` lines (HTML ``<style>`` or ``css``)."""

    def _line(line: str) -> str:
        if len(line) < _COLLAPSED_LINE_MIN or not _CSS_DECLARATION.search(line):
            return line
        if line.count(";") < 1 and "{" not in line:
            return line
        out = re.sub(r"\{\s+", "{\n  ", line)
        out = _STMT_SEMI.sub(";\n  ", out)
        # Keep the closing brace's own indentation: the break goes *before* it.
        return _CLOSING_BRACE.sub(lambda m: f"\n{m.group('indent')}}}", out)

    return "\n".join(_line(line) for line in content.split("\n"))


def _soft_break_python(content: str) -> str:
    """Split jammed ``def``/``class`` headers and comment/statement glue per line."""
    result = content
    if "\n" not in result and len(result) >= 60:
        def_match = _PY_DEF_BODY.search(result)
        if def_match is not None:
            ret = def_match.group("ret")
            header = def_match.group("header") + (f" {ret.strip()}" if ret else "") + ":"
            result = result[: def_match.start()] + f"{header}\n    {def_match.group('body')}" + result[def_match.end() :]
        else:
            class_match = _PY_CLASS_BODY.search(result)
            if class_match is not None:
                result = (
                    result[: class_match.start()]
                    + f"{class_match.group('header')}:\n    {class_match.group('body')}"
                    + result[class_match.end() :]
                )
    return "\n".join(_repair_python_line(line) for line in result.split("\n"))


def _repair_python_line(line: str) -> str:
    """Unstick ``# comment stmt`` and ``]next =`` glue on a single long line."""
    stripped = line.lstrip()
    comment_glue = stripped.startswith("#") and ("=" in stripped or "return" in stripped or "print" in stripped)
    if len(line) < _COLLAPSED_LINE_MIN and not comment_glue:
        return line
    current = line
    comment_match = _PY_COMMENT_THEN_CODE.match(current)
    if comment_match is not None:
        comment = comment_match.group("comment")
        if comment_match.group("colon"):
            comment = f"{comment}:"
        stmt = comment_match.group("stmt") or comment_match.group("assign") or comment_match.group("glued")
        if stmt:
            current = f"{comment}\n{stmt}"
    # May still have ``]result =`` / ``)print(`` on the statement line(s).
    parts = current.split("\n")
    return "\n".join(_PY_DELIM_THEN_STMT.sub(r"\g<delim>\n\g<code>", part) for part in parts)


def _soft_break_statements(content: str) -> str:
    """Split ``a; b; c`` — whole snippet or per long line when partially wrapped."""
    if ";" not in content:
        return content
    if "\n" not in content:
        if len(content) < 60:
            return content
        return _STMT_SEMI.sub(";\n", content)

    def _line(line: str) -> str:
        if len(line) < _COLLAPSED_LINE_MIN or ";" not in line:
            return line
        return _STMT_SEMI.sub(";\n", line)

    return "\n".join(_line(line) for line in content.split("\n"))


def normalize_code_content(content: str, *, language: str = "text") -> str:
    """Entity repair + restore readable line structure for collapsed snippets."""
    result = normalize_code_entities(content)
    result = _expand_literal_escapes(result)
    lang = (language or "text").strip().lower()
    # A lost escape is a break wherever it sits: the whole snippet collapsed, or a
    # partial slip with some real breaks already present. The soft-break passes
    # below then see the same shape they always do.
    result = _repair_dropped_newlines(result, lang=lang)
    if lang in _MARKUP_LANGS or (lang == "text" and result.lstrip().startswith("<!")):
        result = _soft_break_markup(result)
    elif lang in {"css", "scss", "less"}:
        result = _soft_break_css_runs(result)
    if lang in _PYTHON_LANGS:
        result = _soft_break_python(result)
    if lang in {"javascript", "js", "typescript", "ts", "java", "c", "cpp", "go", "rust"}:
        result = _soft_break_statements(result)
    return result


#: Basename only — UI chrome and fence meta never invent directories (Big Tech 2026).
_CODE_FILENAME_MAX = 255


def sanitize_code_filename(value: str | None) -> str | None:
    """Return a safe basename for ``CodeBlock.filename``, or ``None`` when absent/unsafe."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    # Path separators and Windows drives collapse to the final segment only.
    text = text.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not text or text in {".", ".."}:
        return None
    if any(ord(char) < 32 for char in text):
        return None
    return text[:_CODE_FILENAME_MAX]


def parse_fence_info(meta: str) -> tuple[str, str | None]:
    """Split a GFM fence info string into ``(language, filename)``.

    Accepts ``python``, ``python:app.py``, ``python app.py``. A lone ``app.py``
    (no language token) becomes language ``text`` + that basename.
    """
    raw = meta.strip()
    if not raw:
        return "text", None
    if ":" in raw:
        lang_part, _, file_part = raw.partition(":")
    else:
        pieces = raw.split(None, 1)
        lang_part = pieces[0]
        file_part = pieces[1] if len(pieces) > 1 else ""
    language = (lang_part.strip() or "text")[:40]
    if not re.fullmatch(r"[\w+-]+", language):
        return "text", sanitize_code_filename(raw)
    filename = sanitize_code_filename(file_part) if file_part.strip() else None
    return language, filename


__all__ = [
    "normalize_code_content",
    "normalize_code_entities",
    "parse_fence_info",
    "sanitize_code_filename",
]
