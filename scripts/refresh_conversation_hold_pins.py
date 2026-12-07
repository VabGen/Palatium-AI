#!/usr/bin/env python
"""Recompute ``CONVERSATION_HOLD_REVISIONS`` sha256 pins and optional baseline snapshot.

uv run python scripts/refresh_conversation_hold_pins.py --check
uv run python scripts/refresh_conversation_hold_pins.py --write
uv run python scripts/refresh_conversation_hold_pins.py --write --baseline
"""

from __future__ import annotations

import argparse
import re
import sys

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from palatium_ai.application.agents.evals.conversation_hold.fixtures import (  # noqa: E402
    file_sha256,
    fixtures_root,
    write_baseline_report,
)
from palatium_ai.application.agents.evals.conversation_hold.policy import (  # noqa: E402
    CONVERSATION_HOLD_REVISIONS,
)

REGISTRY = _ROOT / "src" / "palatium_ai" / "application" / "agents" / "evals" / "conversation_hold" / "policy.py"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Also rewrite evals/baselines/conversation-hold-*/baseline.json",
    )
    args = parser.parse_args(argv)

    stale: list[str] = []
    for revision in CONVERSATION_HOLD_REVISIONS:
        path = fixtures_root() / revision.relative_path
        actual = file_sha256(path)
        if actual != revision.sha256:
            stale.append(f"{revision.case_id} {revision.sha256[:12]}→{actual[:12]}")

    if args.check:
        if not stale:
            print(f"conversation-hold pins: {len(CONVERSATION_HOLD_REVISIONS)} current")
            return 0
        for line in stale:
            print(f"STALE {line}")
        return 1

    text = REGISTRY.read_text(encoding="utf-8")
    changed = 0
    for revision in CONVERSATION_HOLD_REVISIONS:
        path = fixtures_root() / revision.relative_path
        actual = file_sha256(path)
        if actual == revision.sha256:
            continue
        pattern = re.compile(
            rf'(case_id="{re.escape(revision.case_id)}",\s*'
            rf'relative_path="{re.escape(revision.relative_path)}",\s*'
            rf'sha256=")[0-9a-f]{{64}}(")'
        )
        text, n = pattern.subn(rf"\g<1>{actual}\2", text, count=1)
        if n != 1:
            raise SystemExit(f"could not rewrite pin for {revision.case_id}")
        changed += 1
        print(f"REPIN {revision.case_id}")
    REGISTRY.write_text(text, encoding="utf-8", newline="\n")
    print(f"conversation-hold pins: {changed} updated")
    if args.baseline:
        out = write_baseline_report()
        print(f"baseline written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
