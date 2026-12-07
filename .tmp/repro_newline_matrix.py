"""Matrix: which combination flattens newlines in the coder summary?"""

from __future__ import annotations

import json

from openai import OpenAI

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT
from palatium_ai.domain.agents.coder import CoderOutput

client = OpenAI(base_url="http://127.0.0.1:4000", api_key="sk-3b472smAsxsCSltfv1xgAA")

ASK = (
    "напиши функцию на Python, которая принимает список чисел, удаляет из него все "
    "дубликаты и сортирует по возрастанию. Добавь комментарии к коду. Сгенерируй "
    "HTML-разметку для простой веб-страницы с центрированным заголовком, абзацем "
    "текста и стилизованной синей кнопкой, которая при наведении меняет цвет."
)
PAYLOAD = json.dumps(
    {
        "user_text": ASK,
        "route_plan": ["coder"],
        "context_summary": "",
        "revision_feedback": "",
        "skill_catalog": "",
    },
    ensure_ascii=False,
)

TINY = {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "confidence": {"type": "number"}},
    "required": ["summary", "confidence"],
    "additionalProperties": False,
}
CODER = CoderOutput.model_json_schema()


def run(label: str, schema: dict[str, object], system: str) -> None:
    response = client.chat.completions.create(
        model="tier-small",
        temperature=0.1,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": PAYLOAD},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "Out", "strict": True, "schema": schema},
        },
    )
    raw = response.choices[0].message.content or ""
    try:
        summary = str(json.loads(raw).get("summary", ""))
    except ValueError:
        summary = "<invalid json>"
    fences = summary.count("```")
    print(
        f"{label:38s} real={summary.count(chr(10)):4d} literal={summary.count(chr(92) + 'n'):4d} "
        f"fences={fences} chars={len(raw)}"
    )


for attempt in range(1, 4):
    run(f"coder prompt + CoderOutput schema #{attempt}", CODER, CODER_SYSTEM_PROMPT)
for attempt in range(1, 3):
    run(f"coder prompt + tiny schema #{attempt}", TINY, CODER_SYSTEM_PROMPT)
print("\n=== CoderOutput schema ===")
print(json.dumps(CODER, ensure_ascii=False, indent=1)[:1200])
