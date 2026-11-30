# tests/contract/test_answer_copy_registry.py

"""Copy is data: user-facing prose never lives at the call site.

The class behind the S1 defect and the English HITL card is the same one: a sentence written
where the answer is *assembled* instead of read from a registry. A literal there bypasses the
locale axis (a Russian turn gets English chrome), the wording review, and every test that pins
copy by key — and it only shows up when a live turn happens to take that branch.

Three gates, because the class has three ways in:

* the catalog itself is complete for every shipped locale pair (a missing ``en`` renders
  ``""`` and the caller silently paints nothing);
* code asks for keys that exist (a typo is the same silent empty answer);
* the answer-composition layer holds no prose literal of its own — the block builders get
  their text from a variable, and only the copy owners (the Fluent catalog
  ``src/palatium_ai/locales/*.ftl`` and the domain slot questions) may contain sentences.

Scope is deliberate: ``prompts.py`` and the agent instruction modules are *model* text, not
user-facing copy, and the service-owned HITL lines have their own factory
(``domain/hitl/copy.py``). Widening this gate means migrating those owners first — the
remaining seam is listed in ``docs/slo.md``, not hidden by an allow-list here.
"""

from __future__ import annotations

import ast
import re

from pathlib import Path

import pytest

from palatium_ai.application.i18n import CANONICAL_LOCALES, FORMALITY_VALUES, catalog_keys, catalog_template
from palatium_ai.application.orchestration.writer import _CAPABILITY_CARD_KEYS

_SRC = Path(__file__).resolve().parents[2] / "src" / "palatium_ai"

#: Locales the answer path must ship in full. ``kk`` and the draft locales carry a subset
#: (owner decision), so parity is required for the two canonical answer locales only.
_REQUIRED_LOCALES = CANONICAL_LOCALES

#: Modules that *own* copy by locale: keyed dicts, not sentences at a call site.
_COPY_OWNERS = frozenset(
    {
        "application/agents/formatter/messages.py",
        "application/services/identity_reply.py",
    }
)

#: Where answers are assembled. A sentence here is the S1 class by construction.
#: ``hitl_respond_facade`` is here because it *renders* the approved off-graph confirmation:
#: the sentence is a chat answer, so it owes the turn's locale like any other.
_ANSWER_LAYER = (
    "application/orchestration/writer.py",
    "application/orchestration/nodes.py",
    "application/services/hitl_respond_facade.py",
    "application/agents/formatter",
)

#: Model instructions, not user-facing copy.
_ANSWER_LAYER_EXCLUDED = frozenset({"application/agents/formatter/prompts.py"})

_BLOCK_BUILDERS = frozenset(
    {
        "CalloutBlock",
        "ContentDocument",
        "HeadingBlock",
        "ListItem",
        "ParagraphBlock",
        "QuoteBlock",
        "StepsBlock",
        "TableBlock",
    }
)
_PROSE_KWARGS = frozenset({"body", "caption", "heading", "summary", "text", "title"})

_CYRILLIC = re.compile("[А-Яа-яЁё]")


def _relative(path: Path) -> str:
    return path.relative_to(_SRC).as_posix()


def _answer_layer_files() -> list[Path]:
    files: list[Path] = []
    for entry in _ANSWER_LAYER:
        target = _SRC / entry
        if target.is_dir():
            files.extend(target.rglob("*.py"))
        else:
            files.append(target)
    return [path for path in files if _relative(path) not in _COPY_OWNERS | _ANSWER_LAYER_EXCLUDED]


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Ids of the ``Constant`` nodes that are docstrings — they may say anything."""
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    found: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, owners) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            found.add(id(first.value))
    return found


def _evaluated_strings(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_nodes(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip and node.value.strip()
    ]


def _prose_literals(path: Path) -> list[tuple[int, str, str]]:
    """``(line, keyword, text)`` for a sentence painted by a block builder in-place."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if callee not in _BLOCK_BUILDERS:
            continue
        for keyword in node.keywords:
            if keyword.arg not in _PROSE_KWARGS:
                continue
            value = keyword.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and len(value.value.split()) >= 2:
                found.append((node.lineno, keyword.arg, value.value))
    return found


def _localized_message_keys(path: Path) -> list[tuple[int, str]]:
    """Keys the code asks for as a literal — the ones a typo makes silently empty."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if callee != "localized_message" or len(node.args) < 2:
            continue
        key = node.args[1]
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            found.append((node.lineno, key.value))
    return found


@pytest.mark.parametrize("locale", _REQUIRED_LOCALES)
def test_every_registry_key_is_shipped_in_the_answer_locale(locale: str) -> None:
    keys = catalog_keys("en")
    assert keys, "the reference catalog is empty"
    missing = sorted(
        key for key in keys for formality in FORMALITY_VALUES if not catalog_template(locale, key, formality=formality).strip()
    )
    assert missing == [], f"{locale}: a key without copy renders '' and the caller paints nothing: {missing}"


def test_the_capability_card_is_fully_localized() -> None:
    """The card is closed-list copy; a key missing in one locale drops a whole row."""
    for locale in _REQUIRED_LOCALES:
        for key in (*_CAPABILITY_CARD_KEYS, "budget_exhausted_capability_intro"):
            assert catalog_template(locale, key).strip(), f"{locale}: {key} is missing"


def test_code_asks_the_registry_only_for_keys_it_ships() -> None:
    unknown: list[str] = []
    for path in _SRC.rglob("*.py"):
        unknown.extend(
            f"{path.relative_to(_SRC.parent.parent)}:{line} {key!r} ({locale})"
            for line, key in _localized_message_keys(path)
            for locale in _REQUIRED_LOCALES
            if not catalog_template(locale, key).strip()
        )
    assert unknown == [], "a literal key with no copy is an empty answer: " + ", ".join(unknown)


def test_the_answer_layer_paints_no_prose_literal() -> None:
    violations = [
        f"{path.relative_to(_SRC.parent.parent)}:{line} {keyword}={text!r}"
        for path in _SRC.joinpath("application").rglob("*.py")
        for line, keyword, text in _prose_literals(path)
    ]
    assert violations == [], "user-facing prose belongs to a copy owner, not the call site: " + "; ".join(violations)


def test_the_answer_layer_holds_no_cyrillic_literal() -> None:
    """Russian prose in an assembler is copy that never went through the locale axis."""
    violations = [
        f"{path.relative_to(_SRC.parent.parent)}:{line} {text!r}"
        for path in _answer_layer_files()
        for line, text in _evaluated_strings(path)
        if _CYRILLIC.search(text)
    ]
    assert violations == [], "copy owners are messages.py / identity_reply.py: " + "; ".join(violations)
