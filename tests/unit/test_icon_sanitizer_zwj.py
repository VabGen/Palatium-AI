"""F8: ZWJ/VS16 belong to scripts too — strip them only next to a pictograph (C5).

``_EMOJI_RE`` carried ``U+200D`` (ZWJ) and ``U+FE0F`` (VS16) as global members, so every
answer in Malayalam, Sinhala or Devanagari lost the joiners its conjuncts are built
from: «ന്‍» became «ന്», «ක්‍ර» became «ක්ර». The code points are the same, but their
*meaning* depends on the neighbour — next to an emoji they are presentation modifiers,
inside Indic script they are part of the letter.

Mutation check: with VS16/ZWJ back in the global class, every ``test_*_keeps_its_joiner``
test fails, and with them removed from the cluster the family/keycap tests leave an
orphan joiner behind.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter.icon_sanitizer import (
    sanitize_markdown_buffer,
    split_stream_chunk,
    strip_emoji,
)

#: Malayalam chillu (na + virama + ZWJ) — dropping the ZWJ changes the letter.
MALAYALAM_CHILLU = "\u0d28\u0d4d\u200d"
#: Sinhala conjunct (ka + virama + ZWJ + ra).
SINHALA_CONJUNCT = "\u0d9a\u0dca\u200d\u0dbb"
#: Devanagari conjunct (ka + virama + ZWJ + ssa).
DEVANAGARI_CONJUNCT = "\u0915\u094d\u200d\u0937"
#: Arabic letters joined with an explicit ZWJ (rendering hint, not a word separator).
ARABIC_JOINED = "\u0627\u200d\u0628"
#: Family emoji: three pictographs joined by ZWJ — the joiner belongs to the emoji.
FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
#: Keycap emoji: ASCII digit + VS16 + U+20E3 — VS16 comes after a non-pictograph.
KEYCAP_ONE = "1\ufe0f\u20e3"


@pytest.mark.parametrize(
    "text, script",
    (
        (f"ഒപ്പം {MALAYALAM_CHILLU} എന്ന്", "malayalam"),
        (f"සහ {SINHALA_CONJUNCT} යන", "sinhala"),
        (f"और {DEVANAGARI_CONJUNCT} यह", "devanagari"),
        (f"و {ARABIC_JOINED} هنا", "arabic"),
    ),
)
def test_each_script_keeps_its_joiner(text: str, script: str) -> None:
    """The joiner is part of the word: stripping it changes the script, not the emoji."""
    assert strip_emoji(text) == text
    assert sanitize_markdown_buffer(text) == text
    preview, buffered, tail = split_stream_chunk(text, "")
    assert tail == ""
    assert "\u200d" in buffered, script
    assert preview == buffered


def test_a_zwj_emoji_cluster_is_removed_whole() -> None:
    """No orphan joiner may survive the pictographs it joined."""
    cleaned = strip_emoji(f"a {FAMILY} b")
    assert cleaned == "a  b"
    assert "\u200d" not in cleaned


def test_a_keycap_is_removed_whole_not_left_as_a_digit() -> None:
    """``1️⃣`` is one emoji; deleting only VS16/U+20E3 would leave a stray ``1``."""
    assert strip_emoji(f"x {KEYCAP_ONE} y") == "x  y"
    assert "\ufe0f" not in strip_emoji(f"x {KEYCAP_ONE} y")


def test_a_mapped_emoji_with_vs16_still_becomes_an_icon() -> None:
    """VS16 next to a pictograph is still a modifier — the mapped path must not regress."""
    out = sanitize_markdown_buffer("Risk \u26a0\ufe0f here")
    assert '<icon name="warning"/>' in out
    assert "\ufe0f" not in out


def test_a_script_joiner_survives_a_stream_split() -> None:
    """A chunk may end in the middle of a conjunct; the carry must not eat the ZWJ."""
    head = MALAYALAM_CHILLU[:-1]
    preview, buffered, tail = split_stream_chunk(head, "")
    assert tail == ""
    assert preview + "" == buffered
    assert "\u0d4d" in buffered
    _preview2, buffered2, tail2 = split_stream_chunk(MALAYALAM_CHILLU[-1], tail)
    assert tail2 == ""
    assert "\u200d" in buffered2
