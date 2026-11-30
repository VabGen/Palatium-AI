"""I7 — the file is never blamed without a measurement.

Rule: "файл пуст / нет содержимого" may be said only when the reader measured zero content
(``chars_read == 0``, equivalently ``units_total == 0 and units_read == 0``). Anything else is
``partial`` with ``missing[]`` — a statement about coverage, not a diagnosis of the file.

The production defect: a prompt instructed the model to answer "no relevant content" when
retrieval came back empty, which reads to a user as "your file is broken".

Only *string literals* are scanned (comments and docstrings are free to discuss the rule), and
a module may contain such a phrase only if it also measures the file.
"""

from __future__ import annotations

import ast
import re

from pathlib import Path

from tests.support.invariants import read_source, relative, source_files

#: User-facing verdicts about the *file itself* (not about the answer's coverage).
_BLAME = re.compile(r"файл\s+(?:пуст|поврежд\S*)|no relevant content", re.IGNORECASE)
#: The only admissible ground for such a verdict.
_MEASUREMENT = "chars_read"


def _blame_hits(path: Path) -> list[str]:
    """``line: phrase`` for every string constant that diagnoses the file.

    Prompts count, comments and docstrings do not: the rule is about what reaches the user,
    and a comment explaining the rule must stay allowed.
    """
    tree = ast.parse(read_source(path), filename=str(path))
    return [
        f"line {node.lineno}: {match.group(0)!r}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for match in _BLAME.finditer(node.value)
    ]


def test_blame_requires_a_measurement_in_the_same_module() -> None:
    offenders: list[str] = []
    for path in source_files():
        hits = _blame_hits(path)
        if hits and _MEASUREMENT not in read_source(path):
            offenders.append(f"{relative(path)} ({hits[0]})")
    assert not offenders, (
        "I7: a file is diagnosed without a measurement in "
        f"{offenders}. Say 'partial + missing[]' unless chars_read == 0, and let the reader "
        "measure it (SPEC-001 §4: Coverage comes from safe_text, never from the model)."
    )
