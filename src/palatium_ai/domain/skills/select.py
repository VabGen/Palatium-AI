# src/palatium_ai/domain/skills/select.py

"""Select procedural skills from a level-1 catalog by description overlap."""

from __future__ import annotations

import re

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

_CATALOG_LINE = re.compile(r"^- (?P<name>[a-z0-9][a-z0-9_-]{0,63})(?: \[\+ref\])?: (?P<desc>.+)$")
# Unicode word characters: the catalog is read by a Russian-language product, and a
# Latin-only class made every Cyrillic ask invisible to the selector (2026-11-20) —
# skills were indexed, shown in the catalog, and never hydrated for RU traffic.
_TOKEN = re.compile(r"\w{3,}", re.UNICODE)
_CYRILLIC = re.compile(r"[а-яё]", re.UNICODE)
#: Inflected Russian words must meet at the stem: "статью" and "статья" share "стат".
#: Two trailing characters is the conservative cut — enough for case endings
#: (-а/-у/-ы/-ом/-ами), not enough to merge different lexemes. Latin tokens stay exact:
#: they are technical ids and English triggers where a prefix match would blur meaning.
_SUFFIX_CUT = 2
_STEM_MIN = 4

#: Marker of the catalog's explicit "these skills are not in this string" line. It lives
#: here so the renderer and :func:`catalog_overflow_count` cannot drift: a format change
#: that the parser misses would silently disable the search fallback (ADR-0016).
CATALOG_OVERFLOW_MARK = "… +"
_OVERFLOW_LINE_RE = re.compile(r"^- " + re.escape(CATALOG_OVERFLOW_MARK) + r"(\d+) more skills omitted")


def catalog_overflow_count(catalog_text: str) -> int:
    """How many skills ``format_catalog`` left out of the level-1 string (0 = complete).

    The catalog is the selector's entire world: a skill outside it is unreachable until
    something re-queries the full index. This count is the *only* signal that the string
    is not the whole catalog, so hydration uses it to decide whether to search.
    """
    for line in catalog_text.splitlines():
        match = _OVERFLOW_LINE_RE.match(line.strip())
        if match is not None:
            return int(match.group(1))
    return 0


def parse_skill_catalog_entries(catalog_text: str) -> tuple[tuple[str, str], ...]:
    """Parse ``format_catalog`` lines into ``(name, description)`` pairs."""
    entries: list[tuple[str, str]] = []
    for line in catalog_text.splitlines():
        match = _CATALOG_LINE.match(line.strip())
        if match is None:
            continue
        entries.append((match.group("name"), match.group("desc").strip()))
    return tuple(entries)


def select_skills_by_overlap(
    user_text: str,
    entries: Sequence[tuple[str, str]],
    *,
    limit: int = 2,
) -> tuple[str, ...]:
    """Rank catalog entries by token overlap with ``user_text``; return up to ``limit`` names.

    Pure retrieval gate for progressive disclosure (not phrase-list routing, 055).
    Cyrillic tokens are compared at a two-character stem ("статью" ~ "статья");
    Latin tokens are compared exactly. Requires at least one overlapping token of
    length ≥ 4, or two shorter tokens.
    """
    if limit <= 0:
        return ()
    ranked = rank_skill_entries(user_text, entries)
    return tuple(entry.name for entry in ranked if entry.qualified)[:limit]


class SkillRank(BaseModel):
    """One entry's relevance to the turn's ask (``shared == 0`` = no overlap at all)."""

    model_config = ConfigDict(frozen=True)

    name: str
    #: Number of meaningful concepts the ask and the description share. This is the
    #: primary key on purpose: length-normalized scores reward *short* descriptions,
    #: and the catalog compresses descriptions by length — a clipped stub would then
    #: outrank the skill it was clipped for (measured 2026-11-21, see ADR-0015).
    shared: int
    #: Shared tokens / description tokens — a tie-break for equally specific entries.
    score: float
    #: Passed the selection floor (a long shared token, or two short ones). Only
    #: qualified entries may be selected; ``shared`` alone cannot say whether the
    #: shared words are meaningful.
    qualified: bool


def rank_skill_entries(user_text: str, entries: Sequence[tuple[str, str]]) -> tuple[SkillRank, ...]:
    """Rank *every* entry: qualified by specificity, then alphabetically.

    One scorer for two consumers — the selector and the catalog assembler (which spends
    the prompt budget on the entries the selector would actually reach). Two copies of
    the tokenizer would drift, and a catalog that ranks differently from the selector
    would compress the wrong skills.
    """
    query = _tokens(user_text)
    ranked: list[SkillRank] = []
    for name, description in entries:
        desc_tokens = _tokens(description)
        overlap = query & desc_tokens
        ratio = len(overlap) / len(desc_tokens) if desc_tokens else 0.0
        ranked.append(
            SkillRank(
                name=name,
                shared=len(overlap),
                score=ratio,
                qualified=_overlap_qualifies(overlap),
            )
        )
    # Qualified first, then most shared concepts; ratio and name keep two runs equal.
    ranked.sort(key=lambda entry: (not entry.qualified, -entry.shared, -entry.score, entry.name))
    return tuple(ranked)


def _tokens(text: str) -> frozenset[str]:
    return frozenset(_stem(token) for token in _TOKEN.findall(text.lower()))


def _stem(token: str) -> str:
    """Cyrillic: drop a two-character ending for matching; Latin: keep exact."""
    if not _CYRILLIC.search(token):
        return token
    return token[: max(_STEM_MIN, len(token) - _SUFFIX_CUT)]


def _overlap_qualifies(overlap: frozenset[str]) -> bool:
    if any(len(token) >= 4 for token in overlap):
        return True
    return len(overlap) >= 2
