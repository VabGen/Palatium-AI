import sys

sys.path.insert(0, "src")
from pathlib import Path

from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy

text = Path("tests/fixtures/agent_n/contract_87_fragments.txt").read_text(encoding="utf-8")
for h in ValueGroundingPolicy.extract_field_hits(text):
    print(h.field_id, "|", h.value.replace("\t", " | ")[:120])
