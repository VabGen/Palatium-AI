"""Print the canonical sha256 of each P7 dataset manifest (same helper the runner uses)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("src")))

from palatium_ai.application.agents.evals.agent_p7.dataset import manifest_sha256

paths = [
    Path("tests/fixtures/agent_p7/diagnosis"),
    Path(".tmp/p7step2/diagnosis_after"),
    Path(".tmp/p7step2/diagnosis_final"),
    Path(".tmp/p7step2/diagnosis_four"),
]
for root in paths:
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        print(f"{root}: no manifest")
        continue
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = len(list(root.glob("*.json"))) - 1
    print(
        f"{root}: manifest_sha256={manifest_sha256(manifest)} files={files} "
        f"turn_count={manifest.get('turn_count')} dialog_turn_count={manifest.get('dialog_turn_count')}"
    )
