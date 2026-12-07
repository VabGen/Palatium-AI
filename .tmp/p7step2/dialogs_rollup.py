"""P7 acceptance: per-dialog rollup for the four contract dialogs (owner item (d))."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

DIALOGS = ("code", "widget", "objection", "prior")


def load(root: Path) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    for path in sorted(root.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("source") == "agent_p7_diagnosis":
            runs.append(raw)
    return runs


def main() -> None:
    root = Path(sys.argv[1])
    state = sys.argv[2] if len(sys.argv) > 2 else "attachments"
    runs = load(root)
    turns: dict[str, list[dict[str, object]]] = defaultdict(list)
    for raw in runs:
        if str(raw.get("state_id")) != state:
            continue
        for turn in raw.get("turns") or []:
            if not isinstance(turn, dict) or turn.get("phase", "dialog") != "dialog":
                continue
            turns[str(raw.get("dialog_id"))].append(turn)

    print(f"state={state} runs={len([r for r in runs if str(r.get('state_id')) == state])}")
    header = "| dialog | turns | fence | contract-topic | code | cyrillic | leaks | refusal | review |"
    print(header)
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for dialog in DIALOGS:
        rows = turns.get(dialog, [])
        if not rows:
            print(f"| {dialog} | 0 | - | - | - | - | - | - | - |")
            continue
        n = len(rows)
        fence = sum(1 for r in rows if "attachment" in (r.get("fence_kinds") or []))
        topic = sum(1 for r in rows if r.get("mentions_contract"))
        code = sum(1 for r in rows if r.get("has_code"))
        cyr = sum(1 for r in rows if r.get("answer_is_cyrillic"))
        leaks = sum(1 for r in rows if r.get("leaks"))
        refusal = sum(1 for r in rows if r.get("refusal_reason"))
        review = sum(1 for r in rows if r.get("requires_review"))
        print(
            f"| {dialog} | {n} | {fence}/{n} | {topic}/{n} | {code}/{n} | {cyr}/{n} | "
            f"{leaks}/{n} | {refusal}/{n} | {review}/{n} |"
        )

    print()
    for dialog in DIALOGS:
        rows = turns.get(dialog, [])
        if not rows:
            continue
        print(f"--- {dialog}")
        for row in rows[:3]:
            answer = " ".join(str(row.get("answer_text") or "").split())[:220]
            print(
                f"  run{row.get('turn')} src={row.get('answer_source')} "
                f"file_ref={row.get('file_reference')} grounding={row.get('routing_grounding')} "
                f"shape={row.get('response_shape')} path={row.get('answer_path') or '-'} :: {answer}"
            )


if __name__ == "__main__":
    main()
