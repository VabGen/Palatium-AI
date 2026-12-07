# ruff: noqa: T201  (CLI harness: stdout is the report)

"""K0 part 3.3 benchmark: shipping lexical scorer vs the product hybrid ranker.

This measures the code that ships, not a parallel prototype: both rows call the same
functions the turn calls (``format_catalog(query=ask)`` → ``parse_skill_catalog_entries`` →
the ranker). A benchmark with its own copy of the algorithm would report numbers for a
ranker nobody runs.

Not product code and not imported by it: this is a measurement harness for the frozen
`docs/evals/k0` set. It prints aggregates only — per-item diagnostics for the *test* split
are deliberately not printed, because a test set you can debug line by line stops being a
test set.

Run:

    uv run python docs/evals/k0/hybrid_rank_benchmark.py --split both
    uv run python docs/evals/k0/hybrid_rank_benchmark.py --split test --no-signal
"""

from __future__ import annotations

import argparse
import json
import sys

from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from palatium_ai.domain.skills.hybrid import HybridWeights, rank_skill_entries_hybrid  # noqa: E402
from palatium_ai.domain.skills.select import (  # noqa: E402
    parse_skill_catalog_entries,
    select_skills_by_overlap,
)
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import (  # noqa: E402
    FilesystemSkillCatalog,
)

SET_DIR = Path(__file__).resolve().parent
CATALOG_BUDGET = 8_000


def load(split: str) -> list[dict]:
    path = SET_DIR / f"requests_{split}.json"
    return json.loads(path.read_text(encoding="utf-8"))["items"]


def evaluate(rows: list[dict], picker, *, verbose: bool) -> dict:
    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    r1 = r2 = 0
    empty = 0
    detail = []
    for item in rows:
        picked = picker(str(item["text"]))
        expected = set(item["expected"])
        if not picked:
            empty += 1
        if not expected:
            stats[item["category"]][0] += 0
            if verbose and picked:
                detail.append({"id": item["id"], "picked": list(picked), "expected": []})
            continue
        hit1 = bool(picked) and picked[0] in expected
        hit2 = bool(expected & set(picked))
        r1 += int(hit1)
        r2 += int(hit2)
        bucket = stats[item["category"]]
        bucket[0] += 1
        bucket[1] += int(hit1)
        bucket[2] += int(hit2)
        if verbose and not hit2:
            detail.append({"id": item["id"], "picked": list(picked), "expected": sorted(expected)})
    total = sum(v[0] for v in stats.values())
    return {
        "items": len(rows),
        "items_with_expected": total,
        "recall@1": round(r1 / total, 3),
        "recall@2": round(r2 / total, 3),
        "empty_share": round(empty / len(rows), 3),
        "per_category": {
            cat: {
                "n": v[0],
                "r@1": round(v[1] / v[0], 3) if v[0] else None,
                "r@2": round(v[2] / v[0], 3) if v[0] else None,
            }
            for cat, v in sorted(stats.items())
        },
        "detail": detail,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test", "both"), default="both")
    parser.add_argument("--weights", nargs=3, type=float, default=(1.0, 0.5, 2.0), metavar=("LEX", "COS", "DOM"))
    parser.add_argument(
        "--no-signal",
        action="store_true",
        help="hybrid fills every slot (benchmark variant; product keeps require_signal=True)",
    )
    args = parser.parse_args()

    catalog = FilesystemSkillCatalog(
        ("skills/procedural",),
        reference_max_chars=12_000,
        base_dir=ROOT,
        product_lock_path="skills/procedural/skills-lock.json",
    )
    weights = HybridWeights(
        lexical=args.weights[0],
        similarity=args.weights[1],
        domain=args.weights[2],
        require_signal=not args.no_signal,
    )

    def entries_for(ask: str):
        # Same text the turn hands to hydration: the catalog is compressed for this ask.
        text = catalog.format_catalog(max_chars=CATALOG_BUDGET, query=ask)
        return parse_skill_catalog_entries(text)

    def shipping(ask: str) -> tuple[str, ...]:
        return select_skills_by_overlap(ask, entries_for(ask), limit=2)

    def hybrid(ask: str) -> tuple[str, ...]:
        ranked = rank_skill_entries_hybrid(ask, entries_for(ask), weights=weights)
        return tuple(rank.name for rank in ranked if rank.qualified)[:2]

    splits = ("dev", "test") if args.split == "both" else (args.split,)
    for split in splits:
        rows = load(split)
        # Per-item detail only for dev: the test split is reported as aggregates on purpose.
        base = evaluate(rows, shipping, verbose=split == "dev")
        hyb = evaluate(rows, hybrid, verbose=split == "dev")
        print(f"== {split}: {len(rows)} asks, {base['items_with_expected']} with an expected skill")
        print(f"   shipping  r@1={base['recall@1']} r@2={base['recall@2']} empty={base['empty_share']}")
        print(f"   hybrid    r@1={hyb['recall@1']} r@2={hyb['recall@2']} empty={hyb['empty_share']}")
        for cat, row in base["per_category"].items():
            h = hyb["per_category"].get(cat, {})
            print(f"     {cat:12} n={row['n']:3} shipping r@2={row['r@2']}  hybrid r@2={h.get('r@2')}")
        if split == "dev" and base["detail"]:
            print("   dev misses (shipping):", base["detail"])


if __name__ == "__main__":
    main()
