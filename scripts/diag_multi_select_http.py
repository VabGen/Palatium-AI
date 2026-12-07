#!/usr/bin/env python
"""Live multi-select: pick 2/3, cancel card, confirm 0 files."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from diag_doc_continuation_http import (  # type: ignore[import-not-found]
    _mint_token,
    _stream_turn,
    _upload_text,
)


def _http_json(url: str, *, token: str, method: str = "GET", body: dict | None = None) -> dict:
    import urllib.request

    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cards_from_turn(turn: dict[str, object]) -> list[dict[str, object]]:
    result = turn.get("result") if isinstance(turn.get("result"), dict) else {}
    raw = result.get("hitl_cards") if isinstance(result, dict) else None
    if not isinstance(raw, list):
        raw = turn.get("hitl_cards")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _card_options(card: dict[str, object]) -> list[object]:
    raw = card.get("options")
    return raw if isinstance(raw, list) else []


def _final_text(resolve: dict[str, Any]) -> str:
    resumed = resolve.get("resumed") or resolve.get("result") or {}
    final = ""
    if isinstance(resumed, dict):
        output = resumed.get("output") or {}
        if isinstance(output, dict):
            parts = [
                str(block["text"]) for block in (output.get("blocks") or []) if isinstance(block, dict) and block.get("text")
            ]
            final = "\n".join(parts)
        if not final:
            final = str(resumed.get("preview") or resumed.get("summary") or resumed.get("final") or "")
    if not final and isinstance(resolve.get("formatted"), dict):
        formatted = resolve["formatted"]
        output = formatted.get("output") if isinstance(formatted, dict) else None
        if isinstance(output, dict):
            parts = [
                str(block["text"]) for block in (output.get("blocks") or []) if isinstance(block, dict) and block.get("text")
            ]
            final = "\n".join(parts)
    return final


def _mint_card(*, base_url: str, token: str, thread_id: str, ids: dict[str, str]) -> tuple[dict, list[dict]]:
    turn1 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text="перечитай этот файл",
        attachment_ids=list(ids.values()),
    )
    cards = _cards_from_turn(turn1)
    if not cards:
        turn1 = _stream_turn(
            base_url=base_url,
            token=token,
            thread_id=thread_id,
            text="открой один из файлов и кратко перескажи",
            attachment_ids=list(ids.values()),
        )
        cards = _cards_from_turn(turn1)
    return turn1, cards


def _upload_trio(*, base_url: str, token: str, thread_id: str) -> dict[str, str]:
    bodies = {
        "a.txt": "FILE_A_UNIQUE_TOKEN alpha-only-content-777\n",
        "b.txt": "FILE_B_UNIQUE_TOKEN beta-only-content-888\n",
        "c.txt": "FILE_C_UNIQUE_TOKEN gamma-only-content-999\n",
    }
    ids: dict[str, str] = {}
    for name, text in bodies.items():
        ids[name] = _upload_text(
            base_url=base_url,
            token=token,
            thread_id=thread_id,
            filename=name,
            text=text,
        )
    return ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)

    cases: dict[str, object] = {}
    failures: list[str] = []

    # --- Case 1: pick a+b, not c ---
    user_id = f"diag-ms-{uuid4().hex[:8]}"
    thread_id = f"diag-ms-{uuid4().hex[:10]}"
    token = _mint_token(base_url=args.base_url, user_id=user_id)
    ids = _upload_trio(base_url=args.base_url, token=token, thread_id=thread_id)
    turn1, cards = _mint_card(base_url=args.base_url, token=token, thread_id=thread_id, ids=ids)
    pick_report: dict[str, object] = {
        "thread_id": thread_id,
        "turn1_status": turn1.get("status"),
        "card_count": len(cards),
    }
    if not cards:
        pick_report["ok"] = False
        pick_report["error"] = "no file-choice card minted"
        failures.append("pick: no card")
    else:
        card = cards[0]
        options = _card_options(card)
        by_label = {opt["label"]: opt for opt in options if isinstance(opt, dict)}
        by_id = {opt["action_id"]: opt for opt in options if isinstance(opt, dict)}
        a_opt = by_label.get("a.txt")
        b_opt = by_label.get("b.txt")
        if a_opt is None or b_opt is None:
            pick_report["ok"] = False
            pick_report["error"] = "card missing a.txt/b.txt"
            failures.append("pick: missing options")
        else:
            resolve = _http_json(
                f"{args.base_url.rstrip('/')}/api/hitl/{card['card_id']}/respond",
                token=token,
                method="POST",
                body={
                    "action_id": a_opt["action_id"],
                    "action_token": a_opt["action_token"],
                    "action_ids": [a_opt["action_id"], b_opt["action_id"]],
                    "idempotency_key": f"diag-ms-pick-{uuid4().hex[:12]}",
                },
            )
            final_l = _final_text(resolve).casefold()
            used_a = "alpha-only-content-777" in final_l or "file_a_unique_token" in final_l
            used_b = "beta-only-content-888" in final_l or "file_b_unique_token" in final_l
            used_c = "gamma-only-content-999" in final_l or "file_c_unique_token" in final_l
            ok = bool(used_a and used_b and not used_c)
            pick_report.update(
                {
                    "ok": ok,
                    "used_a": used_a,
                    "used_b": used_b,
                    "used_c": used_c,
                    "option_ids": list(by_id),
                }
            )
            if not ok:
                failures.append("pick: expected a+b without c")
    cases["pick_two"] = pick_report

    # --- Case 2: cancel ---
    user_id = f"diag-ms-c-{uuid4().hex[:8]}"
    thread_id = f"diag-ms-c-{uuid4().hex[:10]}"
    token = _mint_token(base_url=args.base_url, user_id=user_id)
    ids = _upload_trio(base_url=args.base_url, token=token, thread_id=thread_id)
    turn1, cards = _mint_card(base_url=args.base_url, token=token, thread_id=thread_id, ids=ids)
    cancel_report: dict[str, object] = {"thread_id": thread_id, "card_count": len(cards)}
    if not cards:
        cancel_report["ok"] = False
        cancel_report["error"] = "no card"
        failures.append("cancel: no card")
    else:
        card = cards[0]
        options = _card_options(card)
        cancel_opt = next(
            (opt for opt in options if isinstance(opt, dict) and opt.get("action_id") == "filesel_cancel"),
            None,
        )
        if cancel_opt is None:
            cancel_report["ok"] = False
            cancel_report["error"] = "filesel_cancel missing on card"
            cancel_report["option_ids"] = [opt.get("action_id") for opt in options if isinstance(opt, dict)]
            failures.append("cancel: filesel_cancel missing")
        else:
            resolve = _http_json(
                f"{args.base_url.rstrip('/')}/api/hitl/{card['card_id']}/respond",
                token=token,
                method="POST",
                body={
                    "action_id": cancel_opt["action_id"],
                    "action_token": cancel_opt["action_token"],
                    "idempotency_key": f"diag-ms-cancel-{uuid4().hex[:12]}",
                },
            )
            final_l = _final_text(resolve).casefold()
            used_any = any(
                token in final_l
                for token in (
                    "alpha-only-content-777",
                    "beta-only-content-888",
                    "gamma-only-content-999",
                    "file_a_unique_token",
                    "file_b_unique_token",
                    "file_c_unique_token",
                )
            )
            status = (resolve.get("resolve") or {}).get("card", {}).get("status")
            ok = status in {"resolved", "completed", "approved", "denied", "dismissed"} or not used_any
            # Soft: cancel must not fence any of the three unique tokens.
            cancel_report.update(
                {
                    "ok": not used_any,
                    "resolve_status": status,
                    "used_file_token": used_any,
                    "final_preview": _final_text(resolve)[:300],
                }
            )
            if used_any:
                failures.append("cancel: answer still used a file unique token")
            _ = ok
    cases["cancel"] = cancel_report

    # --- Case 3: select 0 files (filesel_none) ---
    user_id = f"diag-ms-n-{uuid4().hex[:8]}"
    thread_id = f"diag-ms-n-{uuid4().hex[:10]}"
    token = _mint_token(base_url=args.base_url, user_id=user_id)
    ids = _upload_trio(base_url=args.base_url, token=token, thread_id=thread_id)
    turn1, cards = _mint_card(base_url=args.base_url, token=token, thread_id=thread_id, ids=ids)
    none_report: dict[str, object] = {"thread_id": thread_id, "card_count": len(cards)}
    if not cards:
        none_report["ok"] = False
        none_report["error"] = "no card"
        failures.append("none: no card")
    else:
        card = cards[0]
        options = _card_options(card)
        none_opt = next(
            (opt for opt in options if isinstance(opt, dict) and opt.get("action_id") == "filesel_none"),
            None,
        )
        if none_opt is None:
            none_report["ok"] = False
            none_report["error"] = "filesel_none missing on card"
            none_report["option_ids"] = [opt.get("action_id") for opt in options if isinstance(opt, dict)]
            failures.append("none: filesel_none missing")
        else:
            resolve = _http_json(
                f"{args.base_url.rstrip('/')}/api/hitl/{card['card_id']}/respond",
                token=token,
                method="POST",
                body={
                    "action_id": none_opt["action_id"],
                    "action_token": none_opt["action_token"],
                    "idempotency_key": f"diag-ms-none-{uuid4().hex[:12]}",
                },
            )
            final_l = _final_text(resolve).casefold()
            used_any = any(
                token in final_l
                for token in (
                    "alpha-only-content-777",
                    "beta-only-content-888",
                    "gamma-only-content-999",
                    "file_a_unique_token",
                    "file_b_unique_token",
                    "file_c_unique_token",
                )
            )
            none_report.update(
                {
                    "ok": not used_any,
                    "used_file_token": used_any,
                    "final_preview": _final_text(resolve)[:300],
                }
            )
            if used_any:
                failures.append("none: answer still used a file unique token")
    cases["select_zero"] = none_report

    report = {
        "ok": not failures,
        "failures": failures,
        "cases": cases,
    }
    out = Path(f"artifacts/writer-tier/diag-multi-select-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "failures": failures, "wrote": str(out)}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        print(f"http error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
