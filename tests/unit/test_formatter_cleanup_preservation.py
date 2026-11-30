"""Cleanup must keep the bytes it was never asked to rewrite (055 / I11, F6).

Two kinds of body reach ``mechanical_cleanup`` whose bytes *are* the answer:

* **fenced code** — the user pastes the block back into a file, so indentation, trailing
  spaces and blank runs inside a fence are content, not sloppy prose (F6);
* **a sealed verbatim body** — OCR / extract / «дай текст» is shown as-is, so appending a
  delimiter the file does not contain invents a byte in the answer (I11).

Outside a fence, and outside a sealed turn, the legacy contract stands: prose is trimmed
and blank runs collapse. The tests pin both the new reconstruction and the control — the
frozen legacy implementation must stay byte-identical on text that has no fence at all.
"""

from __future__ import annotations

import json
import re

from collections.abc import Sequence
from pathlib import Path

import pytest

from palatium_ai.application.agents.formatter import deterministic
from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.application.agents.formatter.parsing import seals_verbatim_body
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.file_reference import FileReferencePolicy

_FENCE = "`" * 3


def _task(*, capabilities: tuple[str, ...] = (), response_shape: str = "auto") -> FormatterInput:
    packet = ContextPacket(
        task_id="t1",
        user_text="дай текст файла",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
        candidate_capabilities=capabilities,
        response_shape=response_shape,  # type: ignore[arg-type]
    )
    return FormatterInput(task_id="t1", context_packet=packet, worker_summary="", response_locale="ru-RU")


# --- the verbatim contract of the flag itself -----------------------------------


def test_a_verbatim_body_with_an_unpaired_fence_gets_no_delimiter_appended() -> None:
    """The defect: cleanup "closes" a fence the extracted file left open.

    A file may legitimately end inside a code region (or contain one unbalanced run);
    appending ``` invents a byte the user pastes back into the document.
    """
    body = f"СЧЁТ 42\nООО Ромашка\n{_FENCE}\nprint(1)"

    assert mechanical_cleanup(body, verbatim=True) == body


def test_a_verbatim_body_keeps_trailing_spaces_and_blank_runs() -> None:
    """Prose cleanliness is not the contract here: the bytes are the answer."""
    body = "строка 1   \n\n\n\nстрока 2  \nитог   "

    assert mechanical_cleanup(body, verbatim=True) == body


def test_a_verbatim_body_still_normalizes_transport_newlines() -> None:
    """``\\r\\n`` is a transport artifact, not content: both modes normalize it."""
    assert mechanical_cleanup("a\r\nb\rc", verbatim=True) == "a\nb\nc"


def test_the_default_still_closes_an_unpaired_fence() -> None:
    """Control: the non-verbatim contract is unchanged by the new parameter."""
    body = f"before\n{_FENCE}python\nprint(1)\n"

    assert mechanical_cleanup(body) == f"before\n{_FENCE}python\nprint(1)\n{_FENCE}"


# --- the decision comes from one policy, not from a local guess -----------------


@pytest.mark.parametrize(
    "capabilities,shape",
    (
        (("verbatim_extraction",), "auto"),
        (("verbatim_extraction",), "prose"),
        (("VERBATIM_EXTRACTION",), "auto"),
        ((), "auto"),
        (("summarize",), "auto"),
        # Defense-in-depth: a synthesis shape blocks seal even when the tag is present.
        (("verbatim_extraction",), "document_analysis"),
    ),
)
def test_seals_verbatim_body_is_the_policy_itself(capabilities: tuple[str, ...], shape: str) -> None:
    """The helper must not re-implement the rule: it is the call ``fast_path`` makes."""
    expected = FileReferencePolicy.seals_thread_file_body(
        candidate_capabilities=capabilities,
        response_shape=shape,
    )

    assert seals_verbatim_body(_task(capabilities=capabilities, response_shape=shape)) is expected


def test_the_deterministic_emit_passes_verbatim_for_a_sealed_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wiring: ``deterministic`` reads the flag from the policy, not from a constant."""
    seen: list[bool] = []
    real = deterministic.mechanical_cleanup

    def spy(text: str, *, verbatim: bool = False) -> str:
        seen.append(verbatim)
        return real(text, verbatim=verbatim)

    monkeypatch.setattr(deterministic, "mechanical_cleanup", spy)

    deterministic.document_from_source_content(
        f"СЧЁТ 42\n{_FENCE}\nprint(1)",
        task_input=_task(capabilities=("verbatim_extraction",)),
    )

    assert seen == [True]


def test_the_deterministic_emit_does_not_pass_verbatim_for_a_plain_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: a normal answer keeps the full cleanup (the flag is not always on)."""
    seen: list[bool] = []
    real = deterministic.mechanical_cleanup

    def spy(text: str, *, verbatim: bool = False) -> str:
        seen.append(verbatim)
        return real(text, verbatim=verbatim)

    monkeypatch.setattr(deterministic, "mechanical_cleanup", spy)

    deterministic.document_from_source_content("Обычный ответ.", task_input=_task())

    assert seen == [False]


# --- an empty sealed body is empty, not a space ---------------------------------------


@pytest.mark.parametrize("source", ("", "   \n\n  ", "\r\n", "\n\n\n"))
def test_an_empty_sealed_body_produces_no_whitespace_block(source: str) -> None:
    """OCR read zero bytes: the honest emit is zero blocks, not one block of ``" "``.

    The old fallback substituted a single space so "a document always has a block", which
    renders as an empty bubble over a file the worker actually measured as empty — the
    verbatim path then lies about the file's content in the one place it must not (I11).
    """
    document = deterministic.document_from_source_content(
        source,
        task_input=_task(capabilities=("verbatim_extraction",)),
    )

    assert document.blocks == (), f"no block may be invented for {source!r}"
    assert document.title is None
    assert document.plain_text() == "(empty)", "the transcript sees emptiness, not a space"


def test_an_empty_unsealed_body_is_also_left_empty() -> None:
    """Control: the space paragraph was never a verbatim-only defect, so it is gone here too."""
    document = deterministic.document_from_source_content("   \n", task_input=_task())

    assert document.blocks == ()
    assert document.plain_text() == "(empty)"


# --- F6: a fence is code, so cleanup must not rewrite what is inside it ---------------
#
# The control below freezes the pre-F6 implementation: it cleaned *every* line, code
# included. On text that has no fence at all the two must agree byte for byte; where a
# fence exists they are allowed to differ, and the cases after the control pin exactly
# where.

_GOLDEN_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "lint" / "legit_answers.jsonl"
#: The pre-F6 implementation, frozen here as the control. It cleaned *every* line, code
#: included; the regression test below proves the fence-aware rewrite did not change the
#: result on text that has no fences at all.
_LEGACY_MULTI_BLANK = re.compile(r"\n{3,}")


def _legacy_mechanical_cleanup(text: str) -> str:
    if not text:
        return text
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.splitlines()]
    body = _LEGACY_MULTI_BLANK.sub("\n\n", "\n".join(lines)).strip()
    fence_opens = sum(1 for line in body.splitlines() if line.lstrip().startswith("```"))
    if fence_opens % 2 == 1:
        body = f"{body}\n```"
    return body


def _golden_fence_free_markdown() -> list[str]:
    """Curated legitimate answers rendered to GFM, keeping only the fence-free ones.

    The fixture also holds a code-block answer on purpose (lint must not flag ``##`` inside
    code), and a fence is exactly where old and new cleaners *are allowed* to differ. The
    control therefore runs on the fence-free subset and refuses to pass on an empty set.
    """
    documents = [
        ContentDocument.model_validate(json.loads(line)["document"])
        for line in _GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rendered = [document_to_markdown(document) for document in documents]
    fence_free = [text for text in rendered if "```" not in text and "~~~" not in text]
    assert len(fence_free) < len(rendered), "the fixture must still contain the code-block case"
    return fence_free


def test_new_cleanup_matches_the_legacy_cleanup_on_fence_free_golden_answers() -> None:
    """Control (F6a): with no fence in sight, the rewrite must be a no-op difference.

    A fence-aware cleaner rewrites the whole loop; the risk is that prose handling drifts
    with it. The curated set is the only labelled "this answer is fine" corpus, so any
    byte difference there is a regression, not a preference.
    """
    texts = _golden_fence_free_markdown()
    assert texts, "the control needs at least one fence-free fixture answer"

    for text in texts:
        assert mechanical_cleanup(text) == _legacy_mechanical_cleanup(text)


def test_new_cleanup_matches_the_legacy_cleanup_on_sloppy_fence_free_prose() -> None:
    """The control with the noise the old implementation existed for.

    Without trailing spaces and blank runs both cleaners agree trivially; this variant
    makes them do their job, still without a single fence.
    """
    texts = _golden_fence_free_markdown()
    assert texts

    for text in texts:
        sloppy = "\n\n\n" + text.replace("\n", "   \n") + "\n\n\n   "
        assert mechanical_cleanup(sloppy) == _legacy_mechanical_cleanup(sloppy)


def test_a_four_backtick_fence_protects_a_three_backtick_line() -> None:
    """A `` ````` ``` `` opener means the inner triple-backtick line is *content*.

    Mutation: close on any ``` line and the embedded fence ends the outer block; the code
    after it is then cleaned as prose (trailing spaces vanish, blank runs collapse).
    """
    raw = "````markdown\n```python\nx = 1   \n```\n````"

    assert mechanical_cleanup(raw) == raw


@pytest.mark.parametrize("indent", ("", " ", "  ", "   "))
def test_a_fence_may_be_indented_up_to_three_spaces(indent: str) -> None:
    """CommonMark allows up to three spaces before a fence delimiter; the body is code."""
    raw = f"{indent}```python\n  x = 1  \n{indent}```"

    assert mechanical_cleanup(raw) == raw


def test_a_fence_inside_a_list_item_is_code_not_prose() -> None:
    """An indented fence under a list item is still a fence: its blanks and spaces stay."""
    raw = "- item\n\n  ```python\n  x = 1  \n\n\n  y = 2  \n  ```"

    assert mechanical_cleanup(raw) == raw


@pytest.mark.parametrize("closer", ("```   ", "  ```", "   ```   ", "```\t"))
def test_a_closing_fence_with_surrounding_spaces_still_closes(closer: str) -> None:
    """Whitespace around a closing delimiter is chrome, not code: it closes and is stripped."""
    raw = f"```python\nx = 1\n{closer}\nprose  \n\n\n\nmore"

    assert mechanical_cleanup(raw) == f"```python\nx = 1\n{closer.rstrip()}\nprose\n\nmore"


#: Alphabet of a fence-free answer: no backtick and no tilde anywhere, so the generator
#: cannot accidentally produce code. Newlines and spaces are the point of the test.
_PROPERTY_TOKENS = (
    "слово",
    "word",
    "3.5",
    "т.е.",
    "[1]",
    "#",
    "-",
    "|",
    ">",
    " ",
    "  ",
    "\t",
    "   ",
    "\n",
    "\n\n",
    "\n\n\n\n",
    "\r\n",
    "\r",
)


#: A tiny deterministic PRNG: ``random`` is flagged by the project's linter (S311) and
#: this test needs reproducible sequences, not statistical quality.
class _Lcg:
    def __init__(self, seed: int) -> None:
        self._state = seed + 1

    def below(self, bound: int) -> int:
        self._state = (1_103_515_245 * self._state + 12_345) % (2**31)
        return self._state % bound

    def choose(self, values: Sequence[str]) -> str:
        return values[self.below(len(values))]


def _random_fence_free_text(rng: _Lcg) -> str:
    return "".join(rng.choose(_PROPERTY_TOKENS) for _ in range(rng.below(25)))


def test_new_cleanup_matches_the_legacy_cleanup_on_random_fence_free_text() -> None:
    """Property (F6b): on prose the rewrite is behaviour-preserving, not a redefinition.

    ``hypothesis`` is not a project dependency, so the property runs on a seeded
    generator with a fixed corpus size: reproducible in CI, and the counterexample is
    printed in the assertion message instead of a shrinking report.

    The corpus coverage is asserted too — a generator that only produced one-word lines
    would pass this test while never exercising the blank-run and trailing-space rules.
    """
    texts = [_random_fence_free_text(_Lcg(seed)) for seed in range(300)]
    assert any("\n\n\n" in text for text in texts), "the corpus must contain a blank run"
    assert any("  \n" in text or "\t\n" in text for text in texts), "and trailing whitespace"
    assert any("\r" in text for text in texts), "and a non-LF newline"

    for text in texts:
        assert mechanical_cleanup(text) == _legacy_mechanical_cleanup(text), f"diverged on {text!r}"


# --- the first visible line's indent: what the legacy ``.strip()`` did -----------------
#
# ``.strip()`` on the whole text removed the leading whitespace of line 1 too. "Fix the
# fence handling" must not silently change that on prose, because an indented first line
# is not cosmetic: four spaces in GFM start an indented *code block*. These cases pin the
# equivalence, and the two below it pin the one place where the new cleaner must diverge.


@pytest.mark.parametrize(
    "raw",
    (
        "  - пункт один  \n  - пункт два  \n",
        "    - пункт один  \n    - пункт два  \n",
        "  > цитата  \n  > продолжение  \n",
        "  | a | b |\n  |---|---|\n  | 1 | 2 |\n",
        "    1. вложенный  \n    2. ещё  \n",
        "\n\n  - пункт  \n",
    ),
)
def test_the_first_visible_line_loses_its_indent_like_the_legacy_cleaner(raw: str) -> None:
    """A list / quote / table indented at the top of the draft is prose, not code."""
    cleaned = mechanical_cleanup(raw)

    assert cleaned == _legacy_mechanical_cleanup(raw)
    assert not cleaned.startswith((" ", "\t")), "a leading indent would render as a code block"


def test_a_two_space_quote_is_left_as_the_legacy_cleaner_left_it() -> None:
    """Equivalence, not endorsement: only line 1 is de-indented (the legacy contract).

    The second ``>`` line keeps its indent and reaches the user as literal text. That is
    pre-existing behaviour of ``.strip()``, and fixing it means defining a new prose rule
    (``lstrip`` every non-fence line) — a separate decision, not a side effect of F6.
    """
    raw = "  > цитата  \n  > продолжение  \n"

    assert mechanical_cleanup(raw) == "> цитата\n  > продолжение"
    assert mechanical_cleanup(raw) == _legacy_mechanical_cleanup(raw)


def test_a_four_space_indented_list_stays_a_list_not_a_code_block() -> None:
    """The reason the lstrip exists: 4 spaces at the top of GFM would be indented code."""
    from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks

    _title, blocks = gfm_source_blocks(mechanical_cleanup("    - пункт один\n    - пункт два"), max_paragraph_chars=4_000)

    assert [block.type for block in blocks] == ["list"], "an indented first line must not become code"


def test_a_draft_that_opens_with_a_fence_keeps_its_delimiter_indent() -> None:
    """Deliberate divergence from the legacy cleaner: here the indent is fence syntax (F6).

    The legacy cleaner stripped the whole text, so it re-emitted ``\u0060\u0060\u0060python`` at column 0 and
    the code body lost its trailing spaces. A fence may be indented (it sits under a list
    item), so the new cleaner keeps line 1 as it is when it *is* a delimiter.
    """
    raw = "  ```python\n  x = 1  \n  ```"

    assert mechanical_cleanup(raw) == raw, "the fence, its indent and the body are content"
    assert _legacy_mechanical_cleanup(raw) != raw, "the legacy cleaner rewrote this document"


def test_blank_lines_inside_a_code_block_are_not_collapsed() -> None:
    """F6: two blank lines between functions is source, not sloppy prose.

    Mutation: run ``_MULTI_BLANK`` over the whole text again and the gap shrinks to one,
    changing a PEP 8 separation the user pastes back into a file.
    """
    raw = "```python\ndef a():\n    pass\n\n\n\ndef b():\n    pass\n```"

    assert mechanical_cleanup(raw) == raw


def test_trailing_spaces_inside_a_code_block_are_preserved() -> None:
    """F6: trailing whitespace can be part of the code (a literal, a shell heredoc)."""
    raw = "```python\nvalue = 'x  '\nif True:  \n    pass   \n```"

    assert mechanical_cleanup(raw) == raw


def test_prose_outside_a_fence_is_still_cleaned() -> None:
    raw = "line one  \n\n\n\n```python\n  x = 1   \n```   \n"

    assert mechanical_cleanup(raw) == "line one\n\n```python\n  x = 1   \n```"


def test_an_unclosed_fence_keeps_its_body_and_gets_closed_with_its_own_run() -> None:
    raw = "```python\n  x = 1   \n\n\n  y = 2\n"

    assert mechanical_cleanup(raw) == "```python\n  x = 1   \n\n\n  y = 2\n```"


def test_a_paragraph_that_merely_starts_with_backticks_is_not_a_fence() -> None:
    """``\u0060\u0060\u0060inline\u0060\u0060\u0060`` is prose: an info string may not contain a backtick.

    Mutation: treat every line starting with three backticks as a fence and the rest of
    the answer is shipped verbatim (whitespace and all) as if it were code.
    """
    raw = "```value``` is how you write it   \n\n\n\nnext"

    assert mechanical_cleanup(raw) == "```value``` is how you write it\n\nnext"
