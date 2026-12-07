import asyncio
import sys
import uuid

sys.path.insert(0, "src")
sys.path.insert(0, "scripts")
from agent_n_n3_repro import STUB_TXT, _build_docx_bytes, _parse_docx

from palatium_ai.application.agents.text_ingestor.chunking import chunk_text
from palatium_ai.application.services.evidence_verifier import classify_quote
from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy


async def main():
    text = await _parse_docx(_build_docx_bytes(STUB_TXT.read_text(encoding="utf-8")))
    hits = ValueGroundingPolicy.extract_field_hits(text)
    print("hits:", [(h.field_id, h.value[:70]) for h in hits])
    fs = ValueGroundingPolicy.mint_findings(hits, attachment_id=uuid.uuid4(), source_text=text)
    print("findings:", len(fs))
    for f in fs:
        q = f.evidence[0].quote
        print(" -", f.claim[:80], "| verbatim:", classify_quote(q, text))
    print(
        "pending:",
        ValueGroundingPolicy.pending_fields(expected=("parties", "number_date", "subject", "price_terms", "bank"), findings=fs),
    )
    strategy, chunks = chunk_text(text, max_chars=1200)
    print("chunk strategy:", strategy, "chunks:", len(chunks))
    for c in chunks:
        found = ValueGroundingPolicy.extract_field_hits(c.text)
        print("  chunk", c.index, "hits:", sorted({h.field_id for h in found}))


asyncio.run(main())
