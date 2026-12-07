"""Break the residual leak down by dialog/turn and print the leaked asks."""

from __future__ import annotations

import collections
import json
from pathlib import Path

from palatium_ai.domain.policies.file_reference import FileReferencePolicy

ROOT = Path(".tmp/p7step2/diagnosis_after")


def attachment_fence(turn):
    kinds = turn.get("fence_kinds") or []
    sources = turn.get("fence_sources") or []
    return "attachment" in kinds or any("attachment:" in str(s) for s in sources)


def is_leak(turn):
    if not attachment_fence(turn):
        return False
    text = str(turn.get("user_text") or "")
    return not FileReferencePolicy.ask_binds_thread_storage(text) and not bool(turn.get("refers_to_prior"))


turns = []
for path in sorted(ROOT.glob("*.json")):
    if path.name == "manifest.json":
        continue
    raw = json.loads(path.read_text(encoding="utf-8"))
    for turn in raw.get("turns") or []:
        if str(turn.get("phase") or "dialog") == "dialog":
            turns.append(turn)

leaks = [t for t in turns if is_leak(t)]
print("leaks", len(leaks))
print("by state/dialog/turn:", dict(collections.Counter((t["state_id"], t["dialog_id"], t["turn"]) for t in leaks)))
print()
seen = set()
for t in leaks:
    key = (t["state_id"], t["dialog_id"], t["turn"])
    if key in seen:
        continue
    seen.add(key)
    print(key, "|", str(t.get("user_text"))[:60], "| src=", t.get("answer_source"), "| focus=", t.get("attachment_focus"),
          "| kinds=", t.get("task_kind"), "| refers=", t.get("refers_to_prior"),
          "| fence=", [s[:60] for s in (t.get("fence_sources") or [])])
