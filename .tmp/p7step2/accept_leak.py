"""Step-2 acceptance: source-leak under the owner's definition (2026-12-06).

Owner definition
----------------
A turn where the file was uploaded in *this* turn is not a leak. The diagnosis state
encodes that fact: ``attachments`` = upload arrives with this turn (`attach_mode=
"first_turn"`); every other state carries the file from a *previous* turn (`warmup`) or
has no file at all.

    leak = attachment fence in the prompt
           AND the upload did not arrive in this turn
           AND the user's own text neither binds the thread file
               (FileReferencePolicy.ask_binds_thread_storage)
               nor refers back to the prior turn (``refers_to_prior``)

Both sets are measured with the identical function; the ``attachments`` state is reported
separately (0 by definition) so the numbers are comparable.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from palatium_ai.domain.policies.file_reference import FileReferencePolicy  # noqa: E402

UPLOAD_NOW = "attachments"


def attachment_fence(turn: dict[str, object]) -> bool:
    kinds = turn.get("fence_kinds") or []
    sources = turn.get("fence_sources") or []
    return "attachment" in kinds or any("attachment:" in str(s) for s in sources)


def uploaded_this_turn(turn: dict[str, object]) -> bool:
    return str(turn.get("state_id")) == UPLOAD_NOW


def binds_thread_file(turn: dict[str, object]) -> bool:
    return FileReferencePolicy.ask_binds_thread_storage(str(turn.get("user_text") or ""))


def leaks_under_owner_definition(turn: dict[str, object]) -> bool:
    if not attachment_fence(turn):
        return False
    if uploaded_this_turn(turn):
        return False
    return not binds_thread_file(turn) and not bool(turn.get("refers_to_prior"))


def leaks_under_old_definition(turn: dict[str, object]) -> bool:
    if not attachment_fence(turn):
        return False
    return not binds_thread_file(turn) and not bool(turn.get("refers_to_prior"))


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


def report(name: str, turns: list[dict[str, object]]) -> dict[str, tuple[int, int]]:
    total = len(turns)
    fenced = sum(1 for t in turns if attachment_fence(t))
    old = sum(1 for t in turns if leaks_under_old_definition(t))
    new = [t for t in turns if leaks_under_owner_definition(t)]
    print(f"\n{name}: dialog turns={total} fenced={fenced}")
    print(f"  old definition (upload-turn counted): {old} ({100 * old / total:.1f}%)")
    print(f"  OWNER definition (upload-turn excluded): {len(new)} ({100 * len(new) / total:.1f}%)")
    per_state: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for t in turns:
        state = str(t.get("state_id"))
        per_state[state][0] += 1
        if uploaded_this_turn(t):
            per_state[state][2] += 1
        if leaks_under_owner_definition(t):
            per_state[state][1] += 1
    print("  by state (turns | leaks | upload-in-turn):")
    for state in sorted(per_state):
        n, k, up = per_state[state]
        mark = "  <- uploads this turn (0 by definition)" if up else ""
        print(f"    {state:15s} {n:4d} | {k:3d} ({100 * k / n:5.1f}%) | {up:3d}{mark}")
    for t in new:
        print(f"    LEAK state={t.get('state_id')} dialog={t.get('dialog_id')} turn={t.get('turn')} :: {str(t.get('user_text'))[:70]!r}")
    return {state: (v[0], v[1]) for state, v in per_state.items()}


def main() -> None:
    before = turns_of(Path("tests/fixtures/agent_p7/diagnosis"))
    after = turns_of(Path(".tmp/p7step2/diagnosis_final"))
    report("BEFORE (frozen baseline set, tests/fixtures/agent_p7/diagnosis)", before)
    report("AFTER step 2 (7 states x 7 dialogs x 5 runs)", after)

    cells = {t["_combo"] for t in before}
    paired = [t for t in after if t["_combo"] in cells]
    report("AFTER step 2 — restricted to the baseline cells", paired)


if __name__ == "__main__":
    main()
