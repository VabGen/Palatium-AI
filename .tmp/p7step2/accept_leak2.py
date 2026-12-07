"""Step-2 acceptance: source-leak under the owner's definition (2026-12-06), precise form.

Exemption: exactly the turn the file arrives with — ``attachments`` state (attach_mode=
"first_turn"), first turn of the dialog. Later turns of that dialog are ordinary thread
turns and are judged like any other.

    leak = attachment text in the prompt (``fence_kinds`` non-empty with an attachment source)
           AND not the upload turn
           AND the user's text neither binds the thread file
               (FileReferencePolicy.ask_binds_thread_storage)
               nor refers back to the prior turn (``refers_to_prior``)
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from palatium_ai.domain.policies.file_reference import FileReferencePolicy  # noqa: E402

UPLOAD_STATE = "attachments"


def has_attachment_text(turn: dict[str, object]) -> bool:
    """Any fence that carries attachment content (upload funnel or tool-result replay)."""
    sources = turn.get("fence_sources") or []
    if any("attachment:" in str(s) for s in sources):
        return True
    return "attachment" in set(map(str, turn.get("fence_kinds") or []))


def is_upload_turn(turn: dict[str, object]) -> bool:
    return str(turn.get("state_id")) == UPLOAD_STATE and int(turn.get("turn") or 0) == 1


def is_leak(turn: dict[str, object]) -> bool:
    if not has_attachment_text(turn):
        return False
    if is_upload_turn(turn):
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


def report(name: str, turns: list[dict[str, object]]) -> None:
    total = len(turns)
    fenced = sum(1 for t in turns if has_attachment_text(t))
    upload_turns = sum(1 for t in turns if is_upload_turn(t))
    old = sum(1 for t in turns if has_attachment_text(t) and not is_upload_turn(t) and not FileReferencePolicy.ask_binds_thread_storage(str(t.get("user_text") or "")) and not bool(t.get("refers_to_prior")))
    leak = [t for t in turns if is_leak(t)]
    print(f"\n{name}")
    print(f"  dialog turns={total} | with attachment text in prompt={fenced} | upload turns={upload_turns}")
    print(f"  source-leak rate = {len(leak)}/{total} = {100 * len(leak) / total:.1f}%")
    per_state: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for t in turns:
        state = str(t.get("state_id"))
        per_state[state][0] += 1
        if has_attachment_text(t):
            per_state[state][2] += 1
        if is_leak(t):
            per_state[state][1] += 1
    for state in sorted(per_state):
        n, k, f = per_state[state]
        print(f"    {state:15s} turns={n:4d} | fenced={f:4d} | leaks={k:3d} ({100 * k / n:5.1f}%)")
    tail = sorted({(str(t.get("state_id")), str(t.get("dialog_id")), int(t.get("turn") or 0)) for t in leak})
    print(f"  leak cells ({len(tail)}): " + ", ".join(f"{s}/{d}#{n}" for s, d, n in tail))


def main() -> None:
    before = turns_of(Path("tests/fixtures/agent_p7/diagnosis"))
    after = turns_of(Path(".tmp/p7step2/diagnosis_final"))
    cells = {t["_combo"] for t in before}
    report("BEFORE — frozen baseline (tests/fixtures/agent_p7/diagnosis)", before)
    report("AFTER step 2 — full 7x7x5", after)
    report("AFTER step 2 — restricted to the baseline cells", [t for t in after if t["_combo"] in cells])


if __name__ == "__main__":
    main()
