"""End-to-end proof of the fix: schema → gateway → coder draft → document blocks."""

from __future__ import annotations

import json

from openai import OpenAI

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT
from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks
from palatium_ai.domain.agents.coder import CoderOutput
from palatium_ai.domain.llm.structured_output import strict_json_schema

client = OpenAI(base_url="http://127.0.0.1:4000", api_key="sk-3b472smAsxsCSltfv1xgAA")

ASK = (
    "напиши функцию на Python, которая принимает список чисел, удаляет из него все "
    "дубликаты и сортирует по возрастанию. Добавь комментарии к коду. Сгенерируй "
    "HTML-разметку для простой веб-страницы с центрированным заголовком, абзацем "
    "текста и стилизованной синей кнопкой, которая при наведении меняет цвет."
)
PAYLOAD = json.dumps(
    {"user_text": ASK, "route_plan": ["coder"], "context_summary": "", "revision_feedback": "", "skill_catalog": ""},
    ensure_ascii=False,
)
SCHEMA = strict_json_schema(CoderOutput)

response = client.chat.completions.create(
    model="tier-small",
    temperature=0.1,
    messages=[
        {"role": "system", "content": CODER_SYSTEM_PROMPT},
        {"role": "user", "content": PAYLOAD},
    ],
    response_format={"type": "json_schema", "json_schema": {"name": "CoderOutput", "strict": True, "schema": SCHEMA}},
)

summary = CoderOutput.model_validate(json.loads(response.choices[0].message.content or "{}")).summary
print(f"newlines in summary: {summary.count(chr(10))}")
_title, blocks = gfm_source_blocks(summary)
print(f"blocks={len(blocks)} types={[b.type for b in blocks]}")
for block in blocks:
    print(f"  lang={getattr(block, 'language', '')!r} lines={block.content.count(chr(10)) + 1}")
print("first line of the draft:", summary.splitlines()[0] if summary else "<empty>")
