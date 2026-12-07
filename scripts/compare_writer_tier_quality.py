#!/usr/bin/env python
r"""Side-by-side writer quality: small vs mid answers (ADR 0028 stage 4 / B §4).

Reads two directories of scenario transcripts (20+ examples per class: social,
document, continuation). Prints a markdown table of ask → small reply → mid reply
so the "smarter" win is visible, not assumed. Does not change product tier.

Expected layout::

    artifacts/writer-tier/quality/
      small/<case_id>.json   # {case_id, class, ask, answer}
      mid/<case_id>.json

Usage::

    uv run python scripts/compare_writer_tier_quality.py \\
      --small-dir artifacts/writer-tier/quality/small \\
      --mid-dir artifacts/writer-tier/quality/mid \\
      --out artifacts/writer-tier/quality/COMPARE.md
"""

from __future__ import annotations

import argparse
import json
import sys

from pathlib import Path
from typing import Any


def _load_cases(directory: Path) -> dict[str, dict[str, Any]]:
    cases: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        case_id = str(payload.get("case_id") or path.stem)
        cases[case_id] = payload
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--small-dir", type=Path, required=True)
    parser.add_argument("--mid-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--min-per-class", type=int, default=20)
    args = parser.parse_args(argv)

    small = _load_cases(args.small_dir)
    mid = _load_cases(args.mid_dir)
    shared = sorted(set(small) & set(mid))
    if not shared:
        raise SystemExit("no overlapping case_id between small and mid dirs")

    by_class: dict[str, list[str]] = {}
    for case_id in shared:
        klass = str(small[case_id].get("class") or mid[case_id].get("class") or "unknown")
        by_class.setdefault(klass, []).append(case_id)

    lines: list[str] = [
        "# Writer tier quality compare (small vs mid)",
        "",
        "ADR 0028 stage 4. Mid is **not** enabled in product until owner OK after latency §3.",
        "",
    ]
    for klass, ids in sorted(by_class.items()):
        lines.append(f"## {klass} (n={len(ids)})")
        if len(ids) < args.min_per_class:
            lines.append(f"_Below floor {args.min_per_class} — treat as draft._")
        lines.append("")
        lines.append("| case | ask | small | mid |")
        lines.append("|---|---|---|---|")
        for case_id in ids:
            ask = str(small[case_id].get("ask") or "")[:120].replace("|", "/")
            a_small = str(small[case_id].get("answer") or "")[:200].replace("|", "/").replace("\n", " ")
            a_mid = str(mid[case_id].get("answer") or "")[:200].replace("|", "/").replace("\n", " ")
            lines.append(f"| `{case_id}` | {ask} | {a_small} | {a_mid} |")
        lines.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({len(shared)} paired cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
