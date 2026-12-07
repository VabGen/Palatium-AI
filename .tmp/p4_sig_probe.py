import asyncio
from pathlib import Path
from uuid import uuid4
from palatium_ai.infrastructure.parsing.document_parser import DocxParser
from palatium_ai.application.services.evidence_measure import worker_result_from_sources

p = Path('tests/fixtures/agent_n/repro/Договор_оказания_услуг.docx')
parsed = asyncio.run(DocxParser(max_chars=200_000).parse(p.read_bytes(), mime_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', filename=p.name))
body = '\n\n'.join(page.text for page in parsed.pages if page.text.strip())
r = worker_result_from_sources(answer='какие реквизиты договора', attachment_id=uuid4(), source_text=body, user_text='какие реквизиты договора', chunks_inspected=1)
print(r.status, r.missing)
for f in r.findings:
    print(f.claim[:180])
