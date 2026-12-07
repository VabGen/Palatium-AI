# tests/contract/test_off_graph_summary_copy.py

"""An approved off-graph card owes a sentence in the *turn's* language, not a Russian constant.

Two defects share one root: the confirmation was assembled where the side effect happened, so
it had no locale and, having no locale, it could not help hardcoding Russian — an English
card got «Запись сохранена в память.». And because the sentence mixed chrome with machine
values, the user read developer jargon («(пустой summary)», «trust=verified», the raw verb
`create` inside a Russian sentence).

The contract pinned here:

* every task prefix maps to a registry **code** (the table holds no prose of its own);
* each code ships in both answer locales;
* the same prefix renders Cyrillic for a Russian turn and Latin for an English one — the axis
  is the turn, not the service;
* a service that measured data keeps the right to speak (``summary`` outranks chrome);
* a code whose placeholder the payload does not supply falls back to the prefix default
  instead of printing ``{skill}`` or a guessed name.
"""

from __future__ import annotations

import re

from collections.abc import Mapping

import pytest

from palatium_ai.application.i18n import catalog_template
from palatium_ai.application.services import hitl_respond_facade as facade
from palatium_ai.application.services.hitl_respond_facade import (
    _OFF_GRAPH_DEFAULT_SUMMARY,
    _formatter_from_off_graph_payload,
    _off_graph_summary_code,
    _render_summary_code,
)
from palatium_ai.application.services.skill_manage_service import _SKILL_ACTION_SUMMARY

_CYRILLIC = re.compile("[А-Яа-яЁё]")
_REQUIRED_LOCALES = ("ru", "en")
_PREFIXES = tuple(prefix for prefix, _code in _OFF_GRAPH_DEFAULT_SUMMARY)


def _message(locale: str, code: str) -> str:
    """The shipped copy for ``code`` — same catalog the runtime reads (Voice, i18n)."""
    return catalog_template(locale, code)


def _render(task_id: str, *, locale: str, payload: Mapping[str, object] | None = None) -> str:
    result = _formatter_from_off_graph_payload(
        task_id=task_id,
        payload={"approved": True} if payload is None else dict(payload),
        locale=locale,
    )
    assert result is not None, task_id
    assert result.output is not None, task_id
    return result.output.preview_text()


@pytest.mark.parametrize("prefix", _PREFIXES)
def test_every_off_graph_prefix_names_a_code_not_a_sentence(prefix: str) -> None:
    """The table is a reason map: a literal here is copy written without a locale."""
    code = _off_graph_summary_code(f"{prefix}abc")
    assert code is not None
    assert not _CYRILLIC.search(code), f"{prefix} carries prose, not a code: {code!r}"
    for locale in _REQUIRED_LOCALES:
        assert _message(locale, code).strip(), f"{locale}: {code} is missing"


@pytest.mark.parametrize("prefix", _PREFIXES)
def test_the_confirmation_follows_the_turn_locale(prefix: str) -> None:
    ru = _render(f"{prefix}abc", locale="ru-RU")
    en = _render(f"{prefix}abc", locale="en-US")

    assert _CYRILLIC.search(ru), f"{prefix}: a Russian turn got {ru!r}"
    assert not _CYRILLIC.search(en), f"{prefix}: an English turn got {en!r}"


@pytest.mark.parametrize("action", sorted(_SKILL_ACTION_SUMMARY))
def test_the_skill_outcome_names_the_action_in_words_not_in_wire_values(action: str) -> None:
    """`create` is a machine Literal; a user reads a verb, and a Russian one in a Russian turn."""
    payload = {
        "summary_code": _SKILL_ACTION_SUMMARY[action],
        "summary_params": {"skill": "meeting-minutes"},
    }

    ru = _render("skill-manage-abc", locale="ru-RU", payload=payload)
    en = _render("skill-manage-abc", locale="en-US", payload=payload)

    assert "meeting-minutes" in ru
    assert "meeting-minutes" in en
    assert action not in ru, f"the wire verb leaked into the Russian sentence: {ru!r}"
    assert _CYRILLIC.search(ru), ru
    assert not _CYRILLIC.search(en), en


def test_measured_data_outranks_the_chrome() -> None:
    """An attachment analysis is a result, not a status line: chrome must not replace it."""
    text = _render(
        "att-analyze-abc",
        locale="ru-RU",
        payload={"summary": "Договор от 01.03.2026, стороны: ООО «Ромашка» и ИП Сидоров."},
    )

    assert text == "Договор от 01.03.2026, стороны: ООО «Ромашка» и ИП Сидоров."


def test_code_execute_chat_doc_hides_untrusted_fence_and_shows_stdout() -> None:
    """ADR 0029: fence is for tools/LLM; chat gets status + stdout CodeBlock (Kimi UX)."""
    payload = {
        "summary_code": "off_graph_code_execute_result",
        "summary_params": {"outcome": "ok", "detail": " (exit 0)"},
        "outcome": "ok",
        "exit_code": 0,
        "stdout": "hello-sandbox\n4",
        "stderr": "",
        "fenced_output": (
            "<<<UNTRUSTED_TOOL_OUTPUT source=code_execute:job-x>>>\n"
            "stdout:\nhello-sandbox\n4\n"
            "stderr:\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
        ),
    }
    result = _formatter_from_off_graph_payload(
        task_id="code-exec-abc",
        payload=payload,
        locale="ru-RU",
    )
    assert result is not None
    assert result.output is not None
    plain = result.output.plain_text()
    assert "UNTRUSTED_TOOL_OUTPUT" not in plain
    assert "hello-sandbox" in plain
    assert "4" in plain
    assert _CYRILLIC.search(result.output.preview_text())
    code_blocks = [b for b in result.output.blocks if getattr(b, "type", None) == "code"]
    assert len(code_blocks) == 1
    assert code_blocks[0].filename == "stdout"
    assert "hello-sandbox" in code_blocks[0].content


def test_a_missing_placeholder_falls_back_instead_of_printing_braces() -> None:
    """Fail-closed: no guessed skill name, no ``{skill}`` on screen — the prefix default."""
    text = _render(
        "skill-manage-abc",
        locale="ru-RU",
        payload={"summary_code": "off_graph_skill_created"},
    )

    assert text == _message("ru", "off_graph_skill_managed")
    assert "{" not in text


def test_an_unknown_code_falls_back_to_the_prefix_default() -> None:
    text = _render(
        "mem-save-abc",
        locale="ru-RU",
        payload={"summary_code": "off_graph_not_a_real_code"},
    )

    assert text == _message("ru", "off_graph_memory_saved")


def test_a_truncated_clear_names_the_cap_instead_of_claiming_everything() -> None:
    """P1-1: hitting the 5000-thread page is a limit, not a silent partial erase.

    The approved card says "your memory"; when the clear could only reach one page, the same
    sentence would be a lie the user cannot detect. The cap travels as ``summary_params`` so
    the number lives in one place (``MAX_CLEAR_THREADS``) and the copy interpolates it.
    """
    payload = {"summary_code": "off_memory_cleared_partial", "summary_params": {"limit": 5000}}

    ru = _render("mem-clear-abc", locale="ru-RU", payload=payload)
    en = _render("mem-clear-abc", locale="en-US", payload=payload)

    assert "5000" in ru
    assert "5000" in en
    assert "{" not in ru
    assert "{" not in en
    assert _CYRILLIC.search(ru), ru
    assert not _CYRILLIC.search(en), en
    # It is a different promise from the complete erase, not the same line in another tone.
    assert ru != _message("ru", "off_graph_memory_cleared")


def test_an_und_locale_uses_the_script_of_the_question_that_was_answered() -> None:
    """No session record is not a reason to switch language: the card text is the signal."""
    assert _render_summary_code("off_graph_memory_saved", locale="und", prose_hint="Сохранить в память?")
    assert _CYRILLIC.search(_render_summary_code("off_graph_memory_saved", locale="und", prose_hint="Сохранить?"))


def test_the_facade_module_holds_no_russian_literal() -> None:
    """The class gate, localized: this module must ask the registry, never carry the sentence."""
    import ast

    from pathlib import Path

    source = Path(facade.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, owners)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    offenders = [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and _CYRILLIC.search(node.value)
    ]

    assert offenders == [], f"copy belongs to the registry: {offenders}"
