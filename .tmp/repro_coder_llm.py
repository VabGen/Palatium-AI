"""Reproduce the coder LLM call against the local LiteLLM gateway (read-only, no DB).

Prints the raw content and whether the summary carries double-escaped newlines.
"""

from __future__ import annotations

import json

from openai import OpenAI

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT
from palatium_ai.domain.agents.coder import CoderOutput

KEY = "sk-3b472smAsxsCSltfv1xgAA"
client = OpenAI(base_url="http://127.0.0.1:4000", api_key=KEY)

user_payload = {
    "user_text": (
        "напиши функцию на Python, которая принимает список чисел, удаляет из него все "
        "дубликаты и сортирует по возрастанию. Добавь комментарии к коду. Сгенерируй "
        "HTML-разметку для простой веб-страницы с центрированным заголовком, абзацем "
        "текста и стилизованной синей кнопкой, которая при наведении меняет цвет."
    ),
    "route_plan": ["coder"],
    "context_summary": "",
    "revision_feedback": "",
    "skill_catalog": "",
}

response = client.chat.completions.create(
    model="tier-small",
    temperature=0.1,
    messages=[
        {"role": "system", "content": CODER_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ],
    response_format={
        "type": "json_schema",
        "json_schema": {
            "name": "CoderOutput",
            "strict": True,
            "schema": CoderOutput.model_json_schema(),
        },
    },
)

raw = response.choices[0].message.content or ""
print("=== RAW HEAD ===")
print(raw[:400])
payload = json.loads(raw)
summary = payload.get("summary", "")
print("=== SUMMARY repr head ===")
print(repr(summary[:400]))
print("literal backslash-n count:", summary.count("\\n"))
print("real newline count:", summary.count("\n"))
print("fence count:", summary.count("```"))
