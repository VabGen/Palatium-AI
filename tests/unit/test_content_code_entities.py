"""Code text stays verbatim and readable: entity + collapsed-newline repairs.

The schema-first Formatter returns ``CodeBlock.content`` as source code. Providers
may HTML-escape quotes or minify multi-statement snippets onto one line; both
reach the user as unreadable chrome. Repairs are structural and idempotent.
"""

from __future__ import annotations

import ast
import re

from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import CodeBlock
from palatium_ai.domain.content.code_text import normalize_code_content, normalize_code_entities
from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.presentation_icons import PresentationIconPolicy


def _task() -> FormatterInput:
    return FormatterInput(
        task_id="t1",
        context_packet=ContextPacket(
            task_id="t1",
            user_text="hi",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
        ),
        worker_summary="x",
        response_locale="ru-RU",
    )


def test_escaped_quotes_are_decoded_once() -> None:
    assert normalize_code_entities("{&quot;name&quot;: &quot;Alice&quot;}") == '{"name": "Alice"}'


def test_double_escaped_quotes_are_decoded_to_single() -> None:
    assert normalize_code_entities("{&amp;quot;name&amp;quot;: 1}") == '{"name": 1}'


def test_apostrophe_entities_are_decoded() -> None:
    assert normalize_code_entities("print(&#39;a&#39;)") == "print('a')"


def test_code_that_shows_an_entity_on_purpose_is_untouched() -> None:
    """``print("&quot;")`` carries raw quotes — that is authored code, not a slip."""
    source = 'print("&quot;")'
    assert normalize_code_entities(source) == source


def test_plain_code_is_untouched() -> None:
    source = 'data = json.loads(\'{"name": "Alice"}\')'
    assert normalize_code_entities(source) == source


def test_markup_entities_are_out_of_scope() -> None:
    """An HTML snippet legitimately contains ``&lt;`` — never unescape it."""
    source = "<div class='x'>&lt;span&gt;</div>"
    assert normalize_code_entities(source) == source


def test_code_block_validator_applies_the_repair() -> None:
    block = CodeBlock(language="python", content="json_string = '{&quot;name&quot;: 1}'")
    assert block.content == "json_string = '{\"name\": 1}'"


def test_gfm_fence_is_repaired_end_to_end() -> None:
    md = "Пример:\n\n```python\njson_string = '{&quot;name&quot;: &quot;Alice&quot;}'\n```\n"
    doc = markdown_to_content_document(md, _task())
    code = next(block for block in doc.blocks if isinstance(block, CodeBlock))
    assert code.content == 'json_string = \'{"name": "Alice"}\''


def test_literal_backslash_n_expands_when_snippet_has_no_newline() -> None:
    raw = "def f():\\n    return 1"
    assert normalize_code_content(raw, language="python") == "def f():\n    return 1"


def test_real_newlines_leave_literal_backslash_n_alone() -> None:
    """A demo that prints ``\\n`` still has other real newlines — leave it."""
    source = 'print("\\n")\nprint("ok")'
    assert normalize_code_content(source, language="python") == source


def test_minified_html_gets_soft_breaks() -> None:
    raw = "<!DOCTYPE html><html><head><title>x</title></head><body><button>Go</button></body></html>"
    out = normalize_code_content(raw, language="html")
    assert "\n" in out
    assert "<head>" in out
    assert out.count("\n") >= 3


def test_minified_python_def_splits_header_from_body() -> None:
    raw = "def remove_duplicates_and_sort(numbers: list) -> list: '''функция принимает список'''\n"
    # Already has a trailing newline from the literal — strip to one-line case.
    raw = raw.rstrip("\n")
    out = normalize_code_content(raw, language="python")
    assert out.startswith("def remove_duplicates_and_sort(numbers: list) -> list:\n")
    assert "'''функция" in out


def test_already_formatted_python_is_untouched() -> None:
    source = "def f(x: int) -> int:\n    return x\n"
    assert normalize_code_content(source, language="python") == source


def test_python_comment_glued_to_statement_splits() -> None:
    """Partial newlines must not skip repair — comment+body on one line stays unreadable."""
    raw = (
        "def remove_duplicates_and_sort(numbers):\n"
        "# Создаем множество из списка, чтобы убрать дубликаты unique_numbers = set(numbers)\n"
        "# Сортируем множество и преобразуем его обратно в список return sorted(unique_numbers)\n"
        "# Пример использования:my_list = [5, 2, 8, 2, 9, 5, 1]"
        "result = remove_duplicates_and_sort(my_list)print(result)"
    )
    out = normalize_code_content(raw, language="python")
    assert "дубликаты\nunique_numbers = set(numbers)" in out
    assert "список\nreturn sorted(unique_numbers)" in out
    assert "использования:\nmy_list = [5, 2, 8, 2, 9, 5, 1]" in out
    assert "]\nresult = remove_duplicates_and_sort(my_list)" in out
    assert ")\nprint(result)" in out


def test_html_style_css_props_soft_break_with_other_newlines() -> None:
    """Tags already wrapped must not block CSS declaration un-minify."""
    raw = (
        "<!DOCTYPE html>\n<html>\n<head>\n<style>\n"
        "body { display: flex; justify-content: center; align-items: center; "
        "height: 100vh; margin: 0; background-color: #f0f0f0; }\n"
        "</style>\n</head>\n<body>\n<button>Нажми меня</button>\n</body>\n</html>"
    )
    out = normalize_code_content(raw, language="html")
    assert "body {\n" in out
    assert "display: flex;\n" in out
    assert "justify-content: center;\n" in out
    assert out.index("display: flex") < out.index("</style>")


def test_indent_shaped_literal_newline_expands_alongside_real_breaks() -> None:
    raw = 'print("hi")\\n    x = 1'
    # One real-looking structure via partial escape — expand indent-shaped \\n.
    out = normalize_code_content(raw, language="python")
    # No real newline yet → full expand path; keep assertion on readable body.
    assert "\n" in out
    assert "x = 1" in out


#: Regression fixture: a provider that consumed the escape backslash and left the
#: letter — the reported one-liner (``def …:n    # …``) exactly as it reached us.
_LOST_ESCAPE_PYTHON = (
    "def remove_duplicates_and_sort(numbers):n    # Преобразуем список в set для удаления дубликатов"
    "n    unique_numbers = set(numbers)n    # Сортируем уникальные элементы и возвращаем новый список"
    "n    sorted_numbers = sorted(unique_numbers)n    return sorted_numbersn# Пример использования:"
    "nmy_list = [4, 2, 5, 2, 4, 1, 3, 1]nresult = remove_duplicates_and_sort(my_list)"
    "nprint(result)  # Вывод: [1, 2, 3, 4, 5]"
)

_LOST_ESCAPE_HTML = (
    "<!DOCTYPE html>n<html lang='ru'>n<head>n    <meta charset='UTF-8'>"
    "n    <title>Простая страница</title>n    <style>n        body {"
    "n            margin: 0;n            background-color: #f4f4f9;"
    "n        }n        .btn {n            color: white;"
    "n            transition: background-color 0.3s ease;n        }"
    "n    </style>n</head>n<body>n    <h1>Привет, мир!</h1>"
    "n    <button class='btn'>Наведи на меня</button>n</body>n</html>"
)


def test_lost_escape_python_is_one_parseable_program() -> None:
    out = normalize_code_content(_LOST_ESCAPE_PYTHON, language="python")
    ast.parse(out)
    assert out.startswith("def remove_duplicates_and_sort(numbers):\n    # Преобразуем")
    assert "\nmy_list = [4, 2, 5, 2, 4, 1, 3, 1]\nresult = remove_duplicates_and_sort" in out
    assert "\nprint(result)  # Вывод: [1, 2, 3, 4, 5]" in out
    assert re.search(r"[^\s]n(?=[ \t]{2,})", out) is None


def test_lost_escape_markup_puts_every_tag_on_its_own_line() -> None:
    out = normalize_code_content(_LOST_ESCAPE_HTML, language="html")
    lines = out.splitlines()
    assert lines[0] == "<!DOCTYPE html>"
    assert ">n" not in out
    assert "</head>\n<body>" in out
    assert "    <title>Простая страница</title>" in lines
    assert "<style>\n        body {" in out
    assert "            margin: 0;\n" in out


def test_lost_escape_css_block_is_unminified() -> None:
    out = normalize_code_content("body {n    margin: 0;n    color: #333;n}", language="css")
    assert "body {\n    margin: 0;\n    color: #333;\n}" in out


def test_a_single_bare_n_is_ordinary_code_and_untouched() -> None:
    """``<b>n</b>`` / one glue is real code: two agreeing glues are the repair signal."""
    assert normalize_code_content("<b>n</b>", language="html") == "<b>n</b>"
    assert normalize_code_content("<div>n</div>", language="html") == "<div>n</div>"


def test_bare_n_is_left_alone_once_real_newlines_exist() -> None:
    """A real newline does not by itself turn a bare ``n`` into a break.

    ``return n     # значение`` is authored code: the letter is a name, and the
    repair is structural (two agreeing glues + a still-parseable snippet).
    """
    source = "def f(n):\n    return n     # значение"
    assert normalize_code_content(source, language="python") == source


def test_lost_escape_repair_is_idempotent() -> None:
    once = normalize_code_content(_LOST_ESCAPE_HTML, language="html")
    assert normalize_code_content(once, language="html") == once
    once_py = normalize_code_content(_LOST_ESCAPE_PYTHON, language="python")
    assert normalize_code_content(once_py, language="python") == once_py


#: Intended program behind the reported screenshot: docstring with PEP 8 blank
#: lines, two adjacent comment lines, a blank line before ``return``. These are the
#: shapes a delimiter-anchored repair cannot rebuild: ``nn`` is a blank line and
#: ``…элементыn    # Сортируем`` has no ``:``/``)`` to anchor on.
_CODE_WITH_DOCSTRING = '''def process_list(numbers):
    """Принимает список чисел, удаляет дубликаты и сортирует их по возрастанию.

    Args:
        numbers (list): Список чисел (int или float).

    Returns:
        list: Отсортированный список уникальных чисел.
    """
    # Удаляем дубликаты, преобразуя список в множество (set)
    # Множество хранит только уникальные элементы
    unique_numbers = set(numbers)

    # Сортируем уникальные элементы по возрастанию
    # sorted() возвращает новый отсортированный список
    sorted_numbers = sorted(unique_numbers)

    return sorted_numbers


# Пример использования:
if __name__ == '__main__':
    my_list = [4, 2, 5, 1, 3, 2, 4, 1, 5]
    result = process_list(my_list)
    print(f'Исходный список: {my_list}')
    print(f'Обработанный список: {result}')
'''


def _collapsed_slip() -> str:
    """Every break lost its backslash — the letter is all that is left."""
    return _CODE_WITH_DOCSTRING.replace("\n", "n")


def _partial_slip() -> str:
    """Some breaks survived, the rest left the bare letter (the screenshot shape)."""
    lines = _CODE_WITH_DOCSTRING.split("\n")
    return "".join(line + ("\n" if index % 3 == 0 else "n") for index, line in enumerate(lines[:-1])) + lines[-1]


def test_collapsed_program_with_docstring_and_blank_lines_is_restored() -> None:
    out = normalize_code_content(_collapsed_slip(), language="python")
    ast.parse(out)
    assert out.strip() == _CODE_WITH_DOCSTRING.strip()
    assert re.search(r"[^\s]n(?=[ \t]{2,})", out) is None


def test_partial_lost_escape_repairs_only_the_lost_breaks() -> None:
    out = normalize_code_content(_partial_slip(), language="python")
    ast.parse(out)
    lines = out.splitlines()
    for expected in (
        "    Args:",
        "        numbers (list): Список чисел (int или float).",
        "    # Сортируем уникальные элементы по возрастанию",
        "    # sorted() возвращает новый отсортированный список",
        "    return sorted_numbers",
        "# Пример использования:",
    ):
        assert expected in lines
    assert re.search(r"[^\s]n(?=[ \t]{2,})", out) is None


def test_partial_lost_escape_repair_is_idempotent() -> None:
    once = normalize_code_content(_partial_slip(), language="python")
    assert normalize_code_content(once, language="python") == once


def test_one_glue_alone_does_not_trigger_the_repair() -> None:
    source = "f()n    x = 1"
    assert normalize_code_content(source, language="python") == source


def test_markup_keeps_letter_n_in_a_multi_line_document() -> None:
    """``<b>n</b>`` is real markup: only a collapsed snippet is repaired."""
    source = "<p>n</p>\n<div>n</div>"
    assert normalize_code_content(source, language="html") == source


def test_code_block_validator_restores_the_reported_collapsed_program() -> None:
    block = CodeBlock(language="python", content=_collapsed_slip())
    ast.parse(block.content)
    assert "numbers):n" not in block.content
    assert "\n    Args:\n" in block.content


def test_code_block_validator_repairs_lost_escape() -> None:
    block = CodeBlock(language="python", content=_LOST_ESCAPE_PYTHON)
    ast.parse(block.content)
    assert "):n" not in block.content


def test_heading_before_code_gets_document_icon_not_chart() -> None:
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        blocks=(
            HeadingBlock(level=2, text="Python: пример", icon="chart"),
            CodeBlock(language="python", content="print(1)"),
        ),
        meta=DocumentMeta(confidence=0.9, kind="report"),
    )
    enriched = PresentationIconPolicy.enrich(doc)
    heading = enriched.blocks[0]
    assert isinstance(heading, HeadingBlock)
    assert heading.icon == "document"


#: Screenshot 2026-12-01: provider kept the ``def`` break, then flattened the body
#: with spaces. The flat form still *parses* (everything after the first ``#`` is a
#: comment), so a parse-only gate would keep the unreadable shape.
_SPACE_COLLAPSED_PYTHON = (
    "def clean_and_sort(numbers):\n"
    "\n"
    "    '''    Принимает список чисел, удаляет из него дубликаты и сортирует по "
    "возрастанию.    Args:        numbers (list): Входной список чисел (int или float).    "
    "Returns:        list: Отсортированный список уникальных чисел.    '''    "
    "# Преобразуем список в множество (set), чтобы автоматически удалить дубликаты.    "
    "# Множество хранит только уникальные элементы.    unique_numbers = set(numbers)        "
    "# Преобразуем множество обратно в список и сортируем его по возрастанию.    "
    "# Функция sorted() возвращает новый отсортированный список.    "
    "sorted_numbers = sorted(unique_numbers)    # Возвращаем результат    "
    "return sorted_numbers# Пример использования:if __name__ == '__main__':    "
    "my_list = [4, 2, 5, 1, 3, 2, 4, 1, 5]    result = clean_and_sort(my_list)    "
    "print(f'Исходный список: {my_list}')    print(f'Обработанный список: {result}')"
)

_SPACE_PADDED_HTML = (
    "<!DOCTYPE html>\n\n<html lang='ru'>\n\n<head>\n\n"
    "    <meta charset='UTF-8'>\n\n"
    "    <meta name='viewport' content='width=device-width, initial-scale=1.0'>\n\n"
    "    <title>Простая страница</title>\n\n"
    "    <style>        /* Стили для центрирования содержимого на странице */        "
    "body {\n\ndisplay: flex;\n\nflex-direction: column;\n"
    "justify-content: center;\nalign-items: center;\n}\n"
    "    </style>\n</head>\n<body>\n<h1>Hi</h1>\n</body>\n</html>"
)


def test_space_collapsed_python_body_is_restored() -> None:
    """Spaces-for-newlines body must grow past the fake three-line parse."""
    assert len(_SPACE_COLLAPSED_PYTHON.splitlines()) == 3
    out = normalize_code_content(_SPACE_COLLAPSED_PYTHON, language="python")
    ast.parse(out)
    lines = out.splitlines()
    assert len(lines) > 10
    assert "    Args:" in lines
    assert "        numbers (list): Входной список чисел (int или float)." in lines
    assert "    Returns:" in lines
    assert "    unique_numbers = set(numbers)" in lines
    assert "    return sorted_numbers" in lines
    assert "    if __name__ == '__main__':" in lines
    assert "        my_list = [4, 2, 5, 1, 3, 2, 4, 1, 5]" in lines
    # Glued hash / docstring padding must be gone.
    assert "sorted_numbers#" not in out
    assert "'''    " not in out


def test_space_collapsed_python_repair_is_idempotent() -> None:
    once = normalize_code_content(_SPACE_COLLAPSED_PYTHON, language="python")
    assert normalize_code_content(once, language="python") == once


def test_space_collapsed_python_does_not_break_valid_multiline() -> None:
    """Authored PEP 8 source must pass through unchanged."""
    assert normalize_code_content(_CODE_WITH_DOCSTRING, language="python") == _CODE_WITH_DOCSTRING


def test_space_padded_html_style_and_blank_tags_are_cleaned() -> None:
    out = normalize_code_content(_SPACE_PADDED_HTML, language="html")
    assert "<style>\n" in out
    assert "*/\nbody {" in out or "*/\nbody{" in out
    # No blank line between adjacent tags.
    assert ">\n\n<" not in out
    # No blank line between CSS declarations after ``{`` / ``;``.
    assert "{\n\n" not in out
    assert ";\n\n" not in out


def test_code_block_validator_restores_space_collapsed_python() -> None:
    block = CodeBlock(language="python", content=_SPACE_COLLAPSED_PYTHON)
    ast.parse(block.content)
    assert "    Args:" in block.content.splitlines()
    assert "sorted_numbers#" not in block.content
