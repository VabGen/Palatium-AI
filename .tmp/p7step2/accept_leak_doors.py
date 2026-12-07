"""Step-2 leak audit split by *door*: direct upload fence vs replayed tool output.

``fence_kinds``:
  * ``attachment``  — the upload funnel put the document into this prompt;
  * ``tool_output`` — a tool result (or a replayed thread tool result) carried it.

The owner's definition removes the upload turn from the numerator. What is left is
attributed here per door, so a fix cannot hide a leak by changing which fence kind it uses.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from palatium_ai.domain.policies.file_reference import FileReferencePolicy  # noqa: E402

UPLOAD_NOW = "attachments"


def doors(turn: dict[str, object]) -> set[str]:
    """Which funnel(s) carried attachment text into this prompt."""
    kinds = set(map(str, turn.get("fence_kinds") or []))
    out: set[str] = set()
    if "attachment" in kinds:
        out.add("upload")
    if "tool_output" in kinds and any("attachment" in str(s) for s in (turn.get("fence_sources") or [])):
        out.add("tool_replay")
    return out


def is_leak(turn: dict[str, object]) -> bool:
    if not doors(turn):
        return False
    if str(turn.get("state_id")) == UPLOAD_NOW:
        return False
    text = str(turn.get("user_text") or "")
    return not FileReferencePolicy.ask_binds_thread_storage(text) and not bool(turn.get("refers_to_prior"))


def turns_of(root: Path) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for path in sorted(root.glob("*.json")):
        if path.name == "manifest.json":
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        for turn in raw.get("turns") or []:
            if str(turn.get("phase") or "dialog") != "dialog":
                continue
            out.append({**turn, "_combo": f"{raw.get('state_id')}_{raw.get('dialog_id')}"})
    return out


def report(name: str, turns: list[dict[str, object]], keep_cells: set[str] | None = None) -> None:
    if keep_cells is not None:
        turns = [t for t in turns if t["_combo"] in keep_cells]
    total = len(turns)
    leak = [t for t in turns if is_leak(t)]
    per_door: dict[str, int] = defaultdict(int)
    for t in leak:
        for door in doors(t):
            per_door[door] += 1
    print(f"\n{name}: dialog turns={total} leaks={len(leak)} ({100 * len(leak) / total:.1f}%)")
    for door in sorted(per_door):
        print(f"  door {door:12s}: {per_door[door]}")
    per_state: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for t in turns:
        state = str(t.get("state_id"))
        per_state[state][0] += 1
        if is_leak(t):
            per_state[state][1] += 1
    for state in sorted(per_state):
        n, k = per_state[state]
        doors_here = sorted({d for t in leak if str(t.get("state_id")) == state for d in doors(t)})
        print(f"    {state:15s} {n:4d} turns | {k:3d} leaks ({100 * k / n:5.1f}%) | doors={doors_here}")
    for t in leak:
        print(
            f"    LEAK {t.get('state_id')}/{t.get('dialog_id')} turn={t.get('turn')} "
            f"doors={sorted(doors(t))} task_kind={t.get('task_kind')} kind={t.get('intent_task_kind')} "
            f"fence_chars={t.get('fence_chars')} tools={t.get('tools')}"
        )


def main() -> None:
    before = turns_of(Path("tests/fixtures/agent_p7/diagnosis"))
    after = turns_of(Path(".tmp/p7step2/diagnosis_final"))
    cells = {t["_combo"] for t in before}
    report("BEFORE (frozen baseline)", before)
    report("AFTER (7x7x5)", after)
    report("AFTER restricted to baseline cells", after, keep_cells=cells)


if __name__ == "__main__":
    main()
