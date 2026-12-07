"""Which schema keyword makes the gateway's constrained decoding flatten newlines?"""

from __future__ import annotations

import json

from openai import OpenAI

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT

client = OpenAI(base_url="http://127.0.0.1:4000", api_key="sk-3b472smAsxsCSltfv1xgAA")

ASK = "напиши функцию на Python с комментариями и HTML-страницу с синей кнопкой"
PAYLOAD = json.dumps({"user_text": ASK}, ensure_ascii=False)


def schema_with(summary_extra: dict[str, object] | None = None) -> dict[str, object]:
    summary: dict[str, object] = {"type": "string"}
    summary.update(summary_extra or {})
    return {
        "type": "object",
        "properties": {
            "summary": summary,
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        },
        "required": ["summary", "confidence"],
        "additionalProperties": False,
    }


def run(label: str, schema: dict[str, object]) -> None:
    response = client.chat.completions.create(
        model="tier-small",
        temperature=0.1,
        messages=[
            {"role": "system", "content": CODER_SYSTEM_PROMPT},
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
    print(f"{label:34s} real={summary.count(chr(10)):3d} fences={summary.count('```')} chars={len(raw)}")


run("plain", schema_with())
run("+ title", schema_with({"title": "Summary"}))
run("+ description", schema_with({"description": "Human-readable plan."}))
run("+ minLength", schema_with({"minLength": 1}))
run("+ title+description+minLength", schema_with({"title": "Summary", "description": "Plan.", "minLength": 1}))
