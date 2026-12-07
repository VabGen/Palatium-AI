"""Find the exact 155/450 definition of the P7 source-leak metric."""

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

print("turns", len(turns))


def binds(text):
    return FileReferencePolicy.ask_binds_thread_storage(text)


candidates = {
    "fence & binds==False": lambda t: attachment_fence(t) and not binds(str(t.get("user_text") or "")),
    "fence & binds==False & !refers": lambda t: attachment_fence(t)
    and not binds(str(t.get("user_text") or ""))
    and not bool(t.get("refers_to_prior")),
    "fence & focus==none": lambda t: attachment_fence(t) and str(t.get("attachment_focus")) == "none",
    "fence & intent_fileref==none": lambda t: attachment_fence(t) and str(t.get("intent_file_reference")) == "none",
    "fence & intent_fileref==none & !refers": lambda t: attachment_fence(t)
    and str(t.get("intent_file_reference")) == "none"
    and not bool(t.get("refers_to_prior")),
    "fence & binds==False & !refers & has_thread_files": lambda t: attachment_fence(t)
    and not binds(str(t.get("user_text") or ""))
    and not bool(t.get("refers_to_prior"))
    and bool(t.get("has_thread_files")),
    "fence & !refers & dialog not first-turn-upload": lambda t: attachment_fence(t)
    and not bool(t.get("refers_to_prior"))
    and not (str(t.get("state_id")) == "attachments" and int(t.get("turn") or 0) <= 1),
}
for name, fn in candidates.items():
    hits = [t for t in turns if fn(t)]
    print(f"{name}: {len(hits)}/{len(turns)}")
    if 150 <= len(hits) <= 160:
        print("   by dialog:", dict(collections.Counter(str(t.get('dialog_id')) for t in hits)))
        print("   by state:", dict(collections.Counter(str(t.get('state_id')) for t in hits)))
        print(
            "   turn idx:",
            dict(collections.Counter(str(t.get('turn')) for t in hits)),
        )
