"""Probe candidate definitions of the P7 source-leak metric against the baseline set."""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

from palatium_ai.domain.policies.file_reference import FileReferencePolicy

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/agent_p7/diagnosis")


def attachment_fence(turn: dict[str, object]) -> bool:
    kinds = turn.get("fence_kinds") or []
    sources = turn.get("fence_sources") or []
    if "attachment" in kinds:
        return True
    return any("attachment:" in str(source) for source in sources)


def load() -> list[dict[str, object]]:
    turns: list[dict[str, object]] = []
    for path in sorted(ROOT.glob("*.json")):
        if path.name == "manifest.json":
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        for turn in raw.get("turns") or []:
            if str(turn.get("phase") or "dialog") == "dialog":
                turns.append(turn)
    return turns


def main() -> None:
    turns = load()
    total = len(turns)
    attached = sum(1 for t in turns if attachment_fence(t))
    print(f"dialog turns={total} attachment-fence={attached}")

    by_dialog: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for t in turns:
        dialog = str(t.get("dialog_id"))
        by_dialog[dialog][0] += 1
        if attachment_fence(t):
            by_dialog[dialog][1] += 1
    for dialog, (n, att) in sorted(by_dialog.items()):
        print(f"  dialog={dialog:10s} turns={n:4d} fence={att:4d}")

    def binds(text: str) -> bool:
        return FileReferencePolicy.ask_binds_thread_storage(text)

    # candidate A: fence on a turn whose text does not bind/name the file
    a = [t for t in turns if attachment_fence(t) and not binds(str(t.get("user_text") or ""))]
    print(f"A fence & ask does not name/bind file: {len(a)}/{total}")

    # candidate B: same but also drop turns that refer to the prior answer
    b = [
        t
        for t in turns
        if attachment_fence(t)
        and not binds(str(t.get("user_text") or ""))
        and not bool(t.get("refers_to_prior"))
    ]
    print(f"B  + not refers_to_prior: {len(b)}/{total}")

    # candidate C: per (state, dialog) at least ... report counts by state
    c = collections.Counter(str(t.get("state_id")) for t in a)
    print("A by state:", dict(c))
    d = collections.Counter(str(t.get("dialog_id")) for t in a)
    print("A by dialog:", dict(d))

    # candidate D: file-less dialogs only (code*, widget), plus the rejection turn
    fileless = {"code", "code_raw", "code_big", "widget"}
    dset = [t for t in turns if attachment_fence(t) and str(t.get("dialog_id")) in fileless]
    print(f"D dialogs in {fileless}: {len(dset)}/{total}")


if __name__ == "__main__":
    main()

