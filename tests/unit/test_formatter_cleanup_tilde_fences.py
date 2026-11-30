"""F14: a tilde fence is a fence, and a hard break already survives the prose trim (C19, C20).

``cleanup`` recognised only backtick delimiters, so a ```` ~~~ ```` block reached the
model as prose: blank runs inside it collapsed and trailing spaces were trimmed. C19 asked
to check ``markdown_parser`` before changing the trailing-space rule — it splits prose by
line, so the two spaces of a GFM hard break were never what kept two lines apart; the
last test pins that, so the rule stays as it is instead of becoming a new one.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks


def test_a_tilde_fence_keeps_its_body_byte_for_byte() -> None:
    raw = "~~~python\nx = 1   \n\n\ny = 2  \n~~~"

    assert mechanical_cleanup(raw) == raw


def test_an_unclosed_tilde_fence_is_closed_with_its_own_run() -> None:
    raw = "~~~python\nx = 1   \n\n\ny = 2\n"

    assert mechanical_cleanup(raw) == "~~~python\nx = 1   \n\n\ny = 2\n~~~"


def test_a_shorter_tilde_run_inside_a_longer_one_is_content() -> None:
    raw = "~~~~markdown\n~~~\nx = 1   \n~~~\n~~~~"

    assert mechanical_cleanup(raw) == raw


def test_a_tilde_line_does_not_close_a_backtick_fence() -> None:
    """CommonMark: a delimiter closes only a fence opened with the same character."""
    raw = "```python\n~~~\nx = 1   \n\n\n```"

    assert mechanical_cleanup(raw) == raw


def test_a_tilde_closer_with_trailing_spaces_closes_and_is_stripped() -> None:
    raw = "~~~python\nx = 1\n~~~   \nprose  \n\n\n\nmore"

    assert mechanical_cleanup(raw) == "~~~python\nx = 1\n~~~\nprose\n\nmore"


def test_a_hard_break_pair_of_lines_stays_two_paragraphs() -> None:
    """C19 is retired by code: ``markdown_parser`` splits prose per line, so trimming the
    two trailing spaces cannot merge an address, a poem or a signature into one line.
    """
    _title, blocks = gfm_source_blocks(mechanical_cleanup("адрес 1  \nадрес 2"), max_paragraph_chars=4_000)

    assert [block.text for block in blocks] == ["адрес 1", "адрес 2"]
