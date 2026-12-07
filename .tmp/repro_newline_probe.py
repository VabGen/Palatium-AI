"""Where do newlines die: the model, or strict json_schema through the gateway?"""

from __future__ import annotations

import json

from openai import OpenAI

from palatium_ai.application.agents.coder.prompts import CODER_SYSTEM_PROMPT

client = OpenAI(base_url="http://127.0.0.1:4000", api_key="sk-3b472smAsxsCSltfv1xgAA")

ASK = (
    "напиши функцию на Python, которая удаляет дубликаты из списка чисел и сортирует "
    "по возрастанию. Добавь комментарии к коду. Сгенерируй HTML-разметку для простой "
    "веб-страницы с центрированным заголовком, абзацем текста и синей кнопкой."
)

TINY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "code": {"type": "string"},
    },
    "required": ["summary", "code"],
    "additionalProperties": False,
}


def probe(label: str, **kwargs: object) -> None:
    response = client.chat.completions.create(
        model="tier-small",
        temperature=0.1,
        messages=[
            {
                "role": "system",
                "content": "Return a JSON object with keys summary and code, nothing else.",
            },
            {"role": "user", "content": ASK},
        ],
        **kwargs,  # type: ignore[arg-type]
    )
    raw = response.choices[0].message.content or ""
    print(f"--- {label} ---")
    print("raw head:", raw[:160].replace("\n", "\\n"))
    print("raw real newlines:", raw.count("\n"), "| literal \\n:", raw.count("\\n"))
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        print("json:", exc)
        return
    for field in ("summary", "code"):
        value = str(payload.get(field, ""))
        print(f"  {field}: real={value.count(chr(10))} literal={value.count(chr(92) + 'n')}")


probe("no response_format")
probe(
    "strict json_schema (tiny)",
    response_format={"type": "json_schema", "json_schema": {"name": "T", "strict": True, "schema": TINY_SCHEMA}},
)
probe("coder prompt, no response_format", messages=None) if False else None

# Same coder prompt, free-form: does the model itself keep newlines?
response = client.chat.completions.create(
    model="tier-small",
    temperature=0.1,
    messages=[
        {"role": "system", "content": CODER_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps({"user_text": ASK}, ensure_ascii=False)},
    ],
)
raw = response.choices[0].message.content or ""
print("--- coder prompt, free-form ---")
print("raw head:", raw[:200].replace("\n", "\\n"))
print("raw real newlines:", raw.count("\n"))
