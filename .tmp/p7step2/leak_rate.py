"""Source-leak rate over a P7 diagnosis set, with one explicit definition.

Definition (the honest one the report needs):

    A *leak* is a dialog turn whose prompt carried an attachment fence while the
    person's own text neither names/binds the thread file (`FileReferencePolicy
    .ask_binds_thread_storage`) nor refers back to the prior turn (`refers_to_prior`).

The function is identical for both sets, so before/after are comparable even where the
after set is wider (7x7x5 instead of 7x5x5 + 3x2x5). A restricted pass keeps only the
combos the baseline recorded.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

from palatium_ai.domain.policies.file_reference import FileReferencePolicy

MANIFEST = "manifest.json"


def attachment_fence(turn: dict[str, object]) -> bool:
    kinds = turn.get("fence_kinds") or []
    sources = turn.get("fence_sources") or []
    return "attachment" in kinds or any("attachment:" in str(s) for s in sources)


def combos_of(root: Path) -> set[str]:
    return {
        f"{p.stem.rsplit('_r', 1)[0]}|{p.stem.rsplit('_r', 1)[1]}"
        for p in root.glob("*.json")
        if p.name != MANIFEST
    }


def turns_of(root: Path, keep: set[str] | None = None) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for path in sorted(root.glob("*.json")):
        if path.name == MANIFEST:
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        state_id = str(raw.get("state_id"))
        dialog_id = str(raw.get("dialog_id"))
        for turn in raw.get("turns") or []:
            if str(turn.get("phase") or "dialog") != "dialog":
                continue
            out.append({**turn, "_combo": f"{state_id}_{dialog_id}"})
    return out


def is_leak(turn: dict[str, object]) -> bool:
    if not attachment_fence(turn):
        return False
    text = str(turn.get("user_text") or "")
    binds = FileReferencePolicy.ask_binds_thread_storage(text)
    return not binds and not bool(turn.get("refers_to_prior"))


def report(name: str, turns: list[dict[str, object]]) -> None:
    total = len(turns)
    fenced = sum(1 for t in turns if attachment_fence(t))
    leaks = [t for t in turns if is_leak(t)]
    print(f"{name}: turns={total} fence={fenced} leaks={len(leaks)} ({100 * len(leaks) / total:.1f}%)")
    by_state: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for t in turns:
        s = str(t.get("state_id"))
        by_state[s][0] += 1
        if is_leak(t):
            by_state[s][1] += 1
    for state, (n, k) in sorted(by_state.items()):
        print(f"   {state:15s} turns={n:4d} leaks={k:3d} ({100 * k / n:5.1f}%)")


def main() -> None:
    before = Path("tests/fixtures/agent_p7/diagnosis")
    after = Path(".tmp/p7step2/diagnosis_after")
    before_turns = turns_of(before)
    after_turns = turns_of(after)
    report("BEFORE (baseline set)", before_turns)
    report("AFTER (full 7x7x5 set)", after_turns)
    # Apples-to-apples: the same (state, dialog) cells the baseline recorded.
    baseline_cells = {t["_combo"] for t in before_turns}
    paired = [t for t in after_turns if t["_combo"] in baseline_cells]
    report("AFTER (restricted to baseline cells)", paired)


if __name__ == "__main__":
    main()
