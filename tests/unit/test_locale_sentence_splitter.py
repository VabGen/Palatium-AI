# tests/unit/test_locale_sentence_splitter.py

"""C's sentence splitter: a dot is a terminator only when nothing says it is an abbreviation.

The per-sentence anchor check (``sentence_group``) compares the markers of each
marker-bearing sentence, so its verdict is only as good as the split. ``_SENTENCE_SPLIT``
finds candidates; ``repair._terminator_is_boundary`` decides. These tests pin the decision
table directly — cheaper and sharper than driving the whole repair with a stub harness
(which lives in ``test_locale_repair_anchors.py``).

Every rule here is structural (case, digits, brackets, one-letter tokens), so Latin and
Cyrillic prose are treated the same and no abbreviation dictionary is needed.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter import repair


def _groups(text: str) -> tuple[tuple[int, ...], ...]:
    """The check's own view: markers per sentence, order inside a sentence preserved."""
    return repair._marker_sentences(text)


def test_a_newline_always_ends_a_sentence_even_before_lowercase() -> None:
    """Blocks are the document's own boundaries; case must not merge two of them."""
    assert _groups("Срок [1].\n\nштраф [2].") == ((1,), (2,))


@pytest.mark.parametrize(
    "text",
    (
        "Оплата позже [1], т.к. договор подписан [2].",
        "Срок [1] — 3 дня, т.е. до пятницы [2].",
        "Столы [1], стулья и т.д. [2].",
        "Офис в U.S. [1], склад в U.S. [2].",
        "Товары, e.g. стулья [1], столы [2].",
        "Плата [1], i.e. the fee [2].",
    ),
)
def test_an_abbreviation_dot_keeps_its_sentence_whole(text: str) -> None:
    """Both markers stay in one group: the abbreviation is inside the sentence, not after it."""
    assert _groups(text) == ((1, 2),)


def test_initials_do_not_split_the_sentence() -> None:
    assert _groups("А. С. Пушкин [1] и В. Г. Белинский [2].") == ((1, 2),)


def test_a_dot_followed_by_an_opening_bracket_is_not_a_boundary() -> None:
    """``etc. [2]`` continues the same sentence — the citation is part of it."""
    assert _groups("Столы [1], стулья, etc. [2].") == ((1, 2),)


def test_a_dot_followed_by_a_lowercase_word_is_not_a_boundary() -> None:
    assert _groups("Delivery takes 10 days [1], i.e. until Friday [2].") == ((1, 2),)


def test_a_decimal_point_is_not_a_sentence_terminator() -> None:
    """A dot without following whitespace is never a candidate in the first place."""
    assert _groups("Ставка 3.5% [1], штраф 3.7% [2].") == ((1, 2),)


def test_a_real_sentence_end_still_splits_and_separates_the_markers() -> None:
    """The guard must not become lenient: this is the merge the check exists to catch."""
    assert _groups("Срок поставки — 10 дней [1]. Штраф — 0,1% в день [2].") == ((1,), (2,))


@pytest.mark.parametrize("terminator", ("!", "?", "…", ";"))
def test_exclamation_question_ellipsis_and_semicolon_always_split(terminator: str) -> None:
    """These carry no abbreviation ambiguity, so no case rule applies to them."""
    assert _groups(f"Срок [1]{terminator} Штраф [2].") == ((1,), (2,))


def test_a_marker_after_a_dot_stays_with_the_previous_sentence_or_starts_its_own() -> None:
    """``[1].`` ends a sentence: the dot follows ``]``, not a word, so it is a real end."""
    assert _groups("Первый [1]. Второй [2].") == ((1,), (2,))


def test_the_documented_deviation_a_one_letter_last_word_merges_with_the_next_sentence() -> None:
    """Known limit, pinned on purpose instead of being left implicit.

    «План Б. Дальше…» — ``Б`` is a one-letter token, so the dot is read as an initial and
    the two sentences merge. Both the measured document and the rewrite go through the
    same rule, so a *relative* grouping change is still visible; the cost is that a
    one-letter last word cannot separate two anchored claims. Fixing it needs a real
    sentence model, which is out of scope for a guard (``docs/slo.md``, 2026-11-27).
    """
    assert _groups("План Б. Дальше [1], потом ещё [2].") == ((1, 2),)


def test_the_splitter_is_language_symmetric_on_a_kept_pattern() -> None:
    """A translation that keeps the abbreviation pattern keeps the grouping, too."""
    source = _groups("Срок [1] — 3 дня, т.е. до пятницы [2].")
    translated = _groups("The term [1] is 3 days, i.e. until Friday [2].")
    assert source == translated == ((1, 2),)
