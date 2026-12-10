"""Apply the reviewed prompt reduction to ``src/`` — exact replacements only.

Reuses ``REPLACEMENTS`` from ``build_proposal.py`` (the proposal the owner approved) and
refuses to run unless every anchor occurs exactly once, so a drifted file fails loudly
instead of silently skipping a block.

Run: uv run python .tmp/prompt_cut/apply_proposal.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPTS))

from build_proposal import HEAD_PROMPTS, REPLACEMENTS  # noqa: E402


def main() -> int:
    text = HEAD_PROMPTS.read_text(encoding="utf-8")
    for index, (old, new) in enumerate(REPLACEMENTS, start=1):
        occurrences = text.count(old)
        if occurrences != 1:
            print(f"replacement {index}: anchor occurs {occurrences} times — aborting")
            return 1
        text = text.replace(old, new)
    HEAD_PROMPTS.write_text(text, encoding="utf-8")
    print(f"applied {len(REPLACEMENTS)} replacements to {HEAD_PROMPTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
