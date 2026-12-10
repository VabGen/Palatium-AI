"""Coder fences carry a basename so the client can pin a file label and tab strip.

Screenshot 2026-12-07: the Coder answered with an unnamed ``python`` fence and an
unnamed ``html`` fence, so the Smart Code Block painted anonymous chrome (language
tag only) and a multi-file answer never read as one project. The parser already
accepts ``lang:basename`` (``code_text.parse_fence_info``); the missing link was the
prompt, so this file pins both halves of that seam.
"""

from __future__ import annotations

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT
from palatium_ai.domain.content import CodeBlock
from palatium_ai.domain.content.markdown_blocks import prose_to_blocks

#: A coder draft shaped the way the prompt now asks for it: two files of one project,
#: fences adjacent, explanation after the group.
_DRAFT = (
    "Два файла одной страницы.\n\n"
    "```html:index.html\n"
    "<!DOCTYPE html>\n"
    '<html lang="ru">\n'
    '  <head><link rel="stylesheet" href="styles.css" /></head>\n'
    '  <body><button class="cta">Нажми</button></body>\n'
    "</html>\n"
    "```\n"
    "```css:styles.css\n"
    ".cta { background: #2563eb; }\n"
    ".cta:hover { background: #1d4ed8; }\n"
    "```\n\n"
    "Не запускалось; открой Preview у HTML-блока.\n"
)


def test_coder_prompt_requires_named_fences() -> None:
    """The rule has to name the wire form the parser reads, or the model cannot obey."""
    assert "python:main.py" in CODER_SYSTEM_PROMPT
    assert "html:index.html" in CODER_SYSTEM_PROMPT
    assert "back-to-back" in CODER_SYSTEM_PROMPT


def test_coder_prompt_never_emits_run_status_prose() -> None:
    """2026-12-09: "Not run." in a draft read as a broken runner chip in the chat.

    The client owns Run and paints the sandbox answer; the draft only carries code.
    """
    assert '"Not run."' in CODER_SYSTEM_PROMPT
    assert "requires_sandbox_exec" in CODER_SYSTEM_PROMPT
    # No few-shot may still teach the old status line.
    assert CODER_SYSTEM_PROMPT.count("Not run.") == 1


def test_named_draft_keeps_filenames() -> None:
    _title, blocks = prose_to_blocks(_DRAFT)
    code = [block for block in blocks if isinstance(block, CodeBlock)]
    assert [block.filename for block in code] == ["index.html", "styles.css"]
    assert [block.language for block in code] == ["html", "css"]


def test_project_fences_stay_adjacent_for_the_tab_strip() -> None:
    """``BlockRenderer`` merges *consecutive* named blocks; prose between them splits tabs."""
    _title, blocks = prose_to_blocks(_DRAFT)
    code = [block for block in blocks if isinstance(block, CodeBlock)]
    first = blocks.index(code[0])
    assert blocks[first + 1] is code[1]
