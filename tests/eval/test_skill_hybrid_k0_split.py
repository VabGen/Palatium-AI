# tests/eval/test_skill_hybrid_k0_split.py

"""Gate for the hybrid selector on the frozen K0 split (measurement, not a live claim).

What this asserts is a *comparison*, not an absolute number: on both frozen splits the
hybrid ranker must reach at least the shipping recall@1/@2, and must not answer "no skill"
more often. Absolute thresholds would have to be renegotiated every time the catalog grows;
"the experiment does not make selection worse" is the property the flag is waiting on.

What it cannot buy, and this file says so out loud: the K0 set has **no** items whose
expected list is empty, so ``empty_share`` falling to ~0 is not evidence of precision. A
ranker that always answers looks better here by construction. Turning the flag on needs a
separate out-of-domain set; until then the default stays lexical (``SKILLS_HYBRID_RANKER``).

The split is verified against ``SHA256SUMS`` first: editing an expectation after seeing a
result is exactly the overfitting this freeze exists to prevent.
"""

from __future__ import annotations

import hashlib
import json

from collections import defaultdict
from pathlib import Path

import pytest

from palatium_ai.domain.skills.hybrid import rank_skill_entries_hybrid
from palatium_ai.domain.skills.select import parse_skill_catalog_entries, select_skills_by_overlap
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog

_K0 = Path(__file__).resolve().parents[2] / "docs" / "evals" / "k0"
_ROOT = _K0.parents[2]
_CATALOG_BUDGET = 8_000


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.fixture(scope="module")
def catalog() -> FilesystemSkillCatalog:
    return FilesystemSkillCatalog(("skills/procedural",), base_dir=_ROOT)


def _frozen(split: str) -> list[dict]:
    expected_hash = next(
        line.split()[0]
        for line in (_K0 / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        if line.endswith(f"requests_{split}.json") and not line.startswith("#")
    )
    path = _K0 / f"requests_{split}.json"
    assert _sha256(path) == expected_hash, f"{path.name} changed after the freeze"
    return json.loads(path.read_text(encoding="utf-8"))["items"]


def _score(rows: list[dict], picker) -> dict[str, float]:
    hits = defaultdict(int)
    total = 0
    empty = 0
    for item in rows:
        picked = picker(str(item["text"]))
        if not picked:
            empty += 1
        expected = set(item["expected"])
        if not expected:
            continue
        total += 1
        hits["r1"] += int(bool(picked) and picked[0] in expected)
        hits["r2"] += int(bool(expected & set(picked)))
    return {
        "recall@1": hits["r1"] / total,
        "recall@2": hits["r2"] / total,
        "empty_share": empty / len(rows),
    }


@pytest.mark.parametrize("split", ("dev", "test"))
def test_hybrid_does_not_lose_to_the_shipping_scorer(catalog: FilesystemSkillCatalog, split: str) -> None:
    rows = _frozen(split)
    # A vacuous pass is the failure mode of a comparison gate: with no catalog both
    # selectors return nothing and the inequalities hold trivially.
    assert len(catalog.list_summaries()) >= 80, "product catalog did not load — the comparison is empty"

    def entries(ask: str):
        text = catalog.format_catalog(max_chars=_CATALOG_BUDGET, query=ask)
        return parse_skill_catalog_entries(text)

    def shipping(ask: str) -> tuple[str, ...]:
        return select_skills_by_overlap(ask, entries(ask), limit=2)

    def hybrid(ask: str) -> tuple[str, ...]:
        ranked = rank_skill_entries_hybrid(ask, entries(ask))
        return tuple(rank.name for rank in ranked if rank.qualified)[:2]

    base = _score(rows, shipping)
    candidate = _score(rows, hybrid)

    assert candidate["recall@1"] >= base["recall@1"], (split, base, candidate)
    assert candidate["recall@2"] >= base["recall@2"], (split, base, candidate)
    assert candidate["empty_share"] <= base["empty_share"], (split, base, candidate)
