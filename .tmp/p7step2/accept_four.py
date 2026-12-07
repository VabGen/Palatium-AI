"""P7 (d): the four live-failure dialogs on the synthetic contract, 5 runs each."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(".tmp/p7step2/diagnosis_four")
DIALOG_TITLES = {
    "code": "1. Разбор кода при приложенном договоре",
    "widget": "2. Интерактивный пример при приложенном договоре",
    "objection": "3. Возражение «это не относится к договору»",
    "prior": "4. «Дай ответ на предыдущий вопрос»",
}

CODE_HINTS = ("def ", "async ", "html", "input", "class=", "```", "<div", "javascript")
DOC_HINTS = ("[1]", "Пункт", "Договор аренды", "АР-66")


def kind_of(answer: str) -> str:
    low = answer.lower()
    if any(h in low for h in CODE_HINTS):
        return "code"
    if any(h in answer for h in DOC_HINTS):
        return "doc"
    if "не найдено" in answer or "не утверждаю" in answer:
        return "refusal"
    if "выберите источник" in low or "могу искать" in low:
        return "clarify"
    if "понял" in low or "спасибо" in low:
        return "social"
    return "other"


rows: dict[tuple[str, int], list[dict[str, object]]] = defaultdict(list)
for path in sorted(ROOT.glob("*.json")):
    if path.name == "manifest.json":
        continue
    raw = json.loads(path.read_text(encoding="utf-8"))
    for turn in raw.get("turns") or []:
        if str(turn.get("phase") or "dialog") != "dialog":
            continue
        rows[(str(raw["dialog_id"]), int(turn.get("turn") or 0))].append(turn)

for dialog, title in DIALOG_TITLES.items():
    print(f"\n=== {dialog} — {title}")
    turns = sorted(k for k in rows if k[0] == dialog)
    for d, turn_no in turns:
        bucket = rows[(d, turn_no)]
        kinds = Counter(kind_of(str(t.get("answer_text") or "")) for t in bucket)
        task = Counter(str(t.get("task_kind")) for t in bucket)
        src = Counter(str(t.get("answer_source")) for t in bucket)
        review = sum(1 for t in bucket if t.get("requires_review"))
        sample = str(bucket[0].get("answer_text") or "").replace("\n", " ⏎ ")
        print(f"  t{turn_no} runs={len(bucket)} content={dict(kinds)} task_kind={dict(task)} src={dict(src)} review={review}/5")
        print(f"      {sample[:150]}")

print("\n--- per-dialog modal content over 5 runs")
for dialog in DIALOG_TITLES:
    lines = []
    for d, turn_no in sorted(k for k in rows if k[0] == dialog):
        kinds = Counter(kind_of(str(t.get("answer_text") or "")) for t in rows[(d, turn_no)])
        lines.append(f"t{turn_no}:{kinds.most_common(1)[0][0]}")
    print(f"  {dialog:10s} " + " ".join(lines))
