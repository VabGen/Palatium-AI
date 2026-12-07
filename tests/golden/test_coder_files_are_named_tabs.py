"""Golden: a coder draft reaches the client as pinned files, not anonymous chrome.

Screenshot 2026-12-07 (two defects, one seam):

* the draft arrived with every line break flattened, so ``blocks=1`` — the client got a
  paragraph of backticks instead of code;
* the fences carried no basename, so even a healthy draft had no ``index.html`` label and
  no tab strip for a two-file answer.

No LLM runs here: the worker writer is the renderer for coder-owned turns (I11), so this
pins the exact seam the Smart Code Block depends on — markdown fences in, ``CodeBlock``
with ``filename`` out, one project's fences adjacent so ``BlockRenderer`` can tab them.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.worker_writer import render_worker_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import CodeBlock, ContentDocument
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_DRAFT = (
    "Питон-функция и страница для неё.\n\n"
    "```python:main.py\n"
    "def clean_and_sort(numbers: list[float]) -> list[float]:\n"
    '    """Удаляет дубликаты и сортирует по возрастанию."""\n'
    "    return sorted(set(numbers))\n"
    "\n"
    "\n"
    'if __name__ == "__main__":\n'
    "    print(clean_and_sort([4, 2, 2, 1]))\n"
    "```\n\n"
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
    "Не запускалось: черновик, не прогон.\n"
)


def _task() -> FormatterInput:
    return FormatterInput(
        task_id="coder-named-fences",
        context_packet=ContextPacket(
            task_id="coder-named-fences",
            user_text="функция на python и простая html-страница с синей кнопкой",
            task_kind="general_request",
            route="coder",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="draft only",
            ),
            context_summary="s",
            candidate_capabilities=(),
        ),
        worker_summary=_DRAFT,
        response_locale="ru-RU",
    )


def test_coder_files_keep_their_names_and_lines() -> None:
    decision = render_worker_document(_task(), worker_confidence=0.9)
    assert decision.rendered
    document = decision.document
    assert isinstance(document, ContentDocument)

    code = [block for block in document.blocks if isinstance(block, CodeBlock)]
    assert [block.filename for block in code] == ["main.py", "index.html", "styles.css"]
    assert [block.language for block in code] == ["python", "html", "css"]
    # The flattened-draft symptom: a wall of code means zero newlines survived.
    assert code[0].content.count("\n") >= 4


def test_one_project_fences_are_adjacent_so_the_client_can_tab_them() -> None:
    decision = render_worker_document(_task(), worker_confidence=0.9)
    document = decision.document
    assert document is not None
    code = [block for block in document.blocks if isinstance(block, CodeBlock)]
    html_index = document.blocks.index(code[1])
    css_index = document.blocks.index(code[2])
    assert css_index == html_index + 1
