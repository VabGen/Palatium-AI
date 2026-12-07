"""Locate the 5-turn difference between 160 and the report's 155."""

from __future__ import annotations

import collections
import json
from pathlib import Path

from palatium_ai.domain.policies.file_reference import FileReferencePolicy

ROOT = Path("tests/fixtures/agent_p7/diagnosis")


def attachment_fence(turn):
    kinds = turn.get("fence_kinds") or []
    sources = turn.get("fence_sources") or []
    return "attachment" in kinds or any("attachment:" in str(s) for s in sources)


turns = []
for path in sorted(ROOT.glob("*.json")):
    if path.name == "manifest.json":
        continue
    raw = json.loads(path.read_text(encoding="utf-8"))
    turns.extend(t for t in raw.get("turns") or [] if str(t.get("phase") or "dialog") == "dialog")

base = [
    t
    for t in turns
    if attachment_fence(t)
    and not FileReferencePolicy.ask_binds_thread_storage(str(t.get("user_text") or ""))
    and not bool(t.get("refers_to_prior"))
]
print("base", len(base))
print("state/turn:", dict(collections.Counter((t['state_id'], t['turn']) for t in base)))

nofirst = [t for t in base if not (t["state_id"] == "attachments" and t["turn"] == 1)]
print("minus attachments turn1:", len(nofirst))

# maybe the report counted model-visible fence only when the answer is not a code sample?
nocode = [t for t in base if not t.get("has_code")]
print("only turns whose answer has no code:", len(nocode))

# maybe it excluded turns where the ask itself contains the contract word
nocontract = [t for t in base if "договор" not in str(t.get("user_text") or "").lower()]
print("ask without 'договор':", len(nocontract))

nocontract2 = [
    t
    for t in base
    if "договор" not in str(t.get("user_text") or "").lower() and "файл" not in str(t.get("user_text") or "").lower()
]
print("ask without 'договор'/'файл':", len(nocontract2))
