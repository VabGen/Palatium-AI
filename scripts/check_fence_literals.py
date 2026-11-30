#!/usr/bin/env python
"""Enforce one fence grammar: ``<<<`` may be spelled only in ``core/prompting`` (S1).

Before S1 the untrusted-envelope delimiters were re-typed in ten modules. A payload
then escaped an envelope in one path and not in another, and a fix could not reach
every copy. The grammar now lives in ``core/prompting/fences.py``; this gate keeps it
there.

Two exemptions, both deliberate:

* **docstrings** — prose that explains the protocol (e.g. why ``role=user`` may not
  carry a marker). Documentation cannot construct an envelope.
* **``prompts.py``** — the prompt *text* must name the envelopes to the model
  (``text between <<<UNTRUSTED_TOOL_OUTPUT>>> and …``). These files are contracts with
  the model, not builders; builders in them call the core API like everyone else.

Everything else composes the marker from ``header_prefix()`` / ``close_marker()`` /
``fence()``. Run ``uv run --no-project python scripts/check_fence_literals.py``
(exit 1 on violations).
"""

from __future__ import annotations

import ast
import sys

from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src" / "palatium_ai"

#: The package that owns the grammar. Any new file here is part of the single source.
_GRAMMAR_PACKAGE = ("core", "prompting")
#: Prompt text files describe the protocol to the model; they are not builders.
_PROMPT_FILE = "prompts.py"
#: The injection scanner states what it detects *independently* of the builder: a
#: detector that imported the grammar constant would go blind on a typo in that
#: constant, and a payload produced by an older builder must stay detectable.
_INDEPENDENT_DETECTOR = "core/security/prompt_injection.py"
#: The only substring that can start or end an envelope in this grammar.
_OPENER = "<<<"


@dataclass(frozen=True, slots=True)
class FenceLiteral:
    """One ``<<<`` occurrence in a non-docstring string literal."""

    path: str
    line: int
    excerpt: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.excerpt!r} — use core/prompting/fences.py"


def _iter_python_files() -> list[Path]:
    return sorted(path for path in _SRC.rglob("*.py") if "__pycache__" not in path.parts)


def _relative(path: Path) -> str:
    return path.relative_to(_SRC).as_posix()


def _is_exempt(path: Path) -> bool:
    relative = _relative(path)
    if path.name == _PROMPT_FILE or relative == _INDEPENDENT_DETECTOR:
        return True
    parts = tuple(relative.split("/"))
    return parts[: len(_GRAMMAR_PACKAGE)] == _GRAMMAR_PACKAGE


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Ids of ``Constant`` nodes that are module/class/function docstrings."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        body = node.body
        if not body:
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.add(id(first.value))
    return found


def collect_literals() -> list[FenceLiteral]:
    """Every ``<<<`` literal that is not grammar, prompt text, or documentation."""
    found: list[FenceLiteral] = []
    for path in _iter_python_files():
        if _is_exempt(path):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:  # pragma: no cover - ruff/compile catch this first
            found.append(FenceLiteral(_relative(path), exc.lineno or 0, f"cannot parse: {exc.msg}"))
            continue
        docstrings = _docstring_nodes(tree)
        relative = _relative(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in docstrings or _OPENER not in node.value:
                continue
            found.append(FenceLiteral(relative, node.lineno, _excerpt(node.value)))
    return found


def _excerpt(value: str, limit: int = 60) -> str:
    index = value.find(_OPENER)
    start = max(0, index - 20)
    piece = value[start : start + limit].replace("\n", "\\n")
    return ("…" if start else "") + piece


def main() -> int:
    violations = collect_literals()
    if not violations:
        print("fence literals: OK")
        return 0
    print(f"fence literals: {len(violations)} violation(s)")
    for violation in violations:
        print(f"  {violation.render()}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
