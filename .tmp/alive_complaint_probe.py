"""One-shot live probe: complaint phrases must not resurrect the canned menu."""

from __future__ import annotations

import json
import sys

from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from smoke_alive_assistant import _mint_dev_token, _post_intent, _summarize  # noqa: E402


def main() -> int:
    base = "http://127.0.0.1:8000"
    user_id = f"probe-{uuid4().hex[:8]}"
    token = _mint_dev_token(base_url=base, user_id=user_id)
    thread_id = f"alive-complaint-{uuid4().hex[:8]}"
    banned = "имя или место"
    cases = (
        "как ты должен ко мне обращаться?",
        "что ты обо мне знаешь?",
        "как меня зовут?",
        "где я живу?",
        "привет, как дела?",
    )
    rows: list[dict[str, object]] = []
    for text in cases:
        result = _post_intent(base_url=base, text=text, thread_id=thread_id, token=token)
        summary = _summarize(result)
        preview = str(summary.get("preview") or "")
        rows.append(
            {
                "ask": text,
                "banned": banned in preview.casefold(),
                "agent_role": summary.get("agent_role"),
                "status": summary.get("status"),
                "preview": preview[:200].replace("\n", " "),
            }
        )
    payload = {
        "thread_id": thread_id,
        "ok": not any(bool(r["banned"]) for r in rows),
        "cases": rows,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
