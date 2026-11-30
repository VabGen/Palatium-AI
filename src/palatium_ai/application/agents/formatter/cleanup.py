# src/palatium_ai/application/agents/formatter/cleanup.py

"""Mechanical prose cleanup before Formatter LLM (no icons/sections/style).

Presentation belongs to the LLM path. This module only normalizes whitespace
and fences so the model receives clean input.

Fenced code is *content*, not prose: inside a fence every byte the user may paste back
into a file is preserved (indentation, trailing spaces, the number of blank lines). Only
the text outside fences is cleaned, and a fence delimiter may be re-emitted without its
trailing spaces because it is chrome.

``verbatim=True`` is for a body that *is* the answer (OCR / extract / «дай текст»): it
skips every rewrite except newline normalization, because "cleaned" bytes there are
edited bytes — a delimiter appended to an unbalanced file is an invention (I11).
"""

from __future__ import annotations

import re

#: A fence opener: three or more backticks or tildes (CommonMark), optionally indented and
#: followed by an info string. The indent class is ``[ \t]*``, not CommonMark's 0–3
#: spaces, deliberately: cleanup also sees fences pushed right by nested lists.
#: See MASTER_PLAN §3.2.3.
_FENCE_OPEN = re.compile(r"^[ \t]*(?P<run>`{3,}|~{3,})(?P<info>.*)$")


def _fence_opener(line: str) -> tuple[str, str, str] | None:
    """``(marker, run, info)`` when ``line`` opens a fence; ``None`` for prose.

    Two marker characters, two rules that are *not* symmetric (C20): a run is three or
    more of the same character, and a backtick fence's info string may not contain a
    backtick — ``\u0060\u0060\u0060value\u0060\u0060\u0060`` at the start of a line is inline code, not a fence.
    A tilde fence has no such restriction.
    """
    match = _FENCE_OPEN.match(line)
    if match is None:
        return None
    run = match.group("run")
    info = match.group("info")
    if run[0] == "`" and "`" in info:
        return None
    return run[0], run, info


def _code_mask(lines: list[str]) -> tuple[set[int], str | None]:
    """Indexes of lines that are fenced content, and the unclosed opening run (if any).

    Delimiters are not content: whitespace after them is meaningless and is stripped with
    the rest of the prose. Everything between them — including blank lines — is content.

    A closer must use the opener's marker character and a run at least as long (CommonMark),
    so a ```` ~~~ ```` line inside a backtick fence is code and a ```` ``` ```` line inside
    a tilde fence is code too (C20 / F14).
    """
    content: set[int] = set()
    open_marker: str | None = None
    open_run: str | None = None
    for index, line in enumerate(lines):
        opener = _fence_opener(line)
        if open_marker is None:
            if opener is not None:
                open_marker, open_run = opener[0], opener[1]
            continue
        if (
            opener is not None
            and opener[0] == open_marker
            and open_run is not None
            and len(opener[1]) >= len(open_run)
            and not opener[2].strip()
        ):
            open_marker, open_run = None, None
            continue
        content.add(index)
    return content, open_run


def _collapse_blank_runs(lines: list[str], content: set[int]) -> list[str]:
    """Collapse 2+ blank lines to one, but never across fenced content (F6).

    A blank run inside a fence is code separation (two blank lines between functions) and
    must survive; the same run between paragraphs is just sloppy whitespace.
    """
    collapsed: list[str] = []
    blank_run: list[int] = []

    def flush() -> None:
        if not blank_run:
            return
        if any(index in content for index in blank_run):
            collapsed.extend(lines[index] for index in blank_run)
        else:
            collapsed.append("")

    for index, line in enumerate(lines):
        if line.strip():
            flush()
            blank_run = []
            collapsed.append(line)
        else:
            blank_run.append(index)
    flush()
    return collapsed


def mechanical_cleanup(text: str, *, verbatim: bool = False) -> str:
    """Strip prose whitespace, collapse prose blanks, close a fence left open.

    ``verbatim`` is the sealed-extraction mode: the body is shown to the user unchanged,
    so only CRLF/CR newlines are normalized (a transport artifact). Trailing spaces, blank
    runs and an unclosed fence all stay as they are — closing one would add a token the
    source file does not contain (I11: formatter renders, it does not author).
    """
    if not text:
        return text
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if verbatim:
        return normalized
    lines = normalized.splitlines()
    content, open_run = _code_mask(lines)
    stripped = [line if index in content else line.rstrip() for index, line in enumerate(lines)]
    # Leading indentation of the *first visible* line was always prose chrome here (the
    # legacy cleaner's ``.strip()`` dropped it), and keeping it is not harmless: four
    # spaces in GFM start an indented code block, so a draft that happened to begin
    # indented would render as code. It is kept only where it can legitimately introduce
    # a fence: CommonMark allows up to three spaces before a delimiter, and ``_FENCE_OPEN``
    # accepts any indent on purpose (nested lists), so "at the line start" is the test.
    for index, line in enumerate(stripped):
        if not line.strip():
            continue
        if index not in content and _fence_opener(line) is None:
            stripped[index] = line.lstrip()
        break
    body = _collapse_blank_runs(stripped, content)
    # Trim blank edges only where they are prose: a blank line inside a fence is content.
    start = 0
    while start < len(body) and not body[start].strip() and start not in content:
        start += 1
    end = len(body)
    while end > start and not body[end - 1].strip() and (end - 1) not in content:
        end -= 1
    body = body[start:end]
    if open_run is not None:
        body.append(open_run)
    return "\n".join(body)
