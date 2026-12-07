#!/usr/bin/env python
r"""Live HTTP repro: SSE painted text must equal final ``result`` text (social).

Usage::

    uv run python scripts/smoke_social_stream_parity_http.py --base-url http://127.0.0.1:8000

Compares concatenated ``answer_delta``/``text_delta`` bodies with the final
``result`` plain text for «привет» and «как у тебя дела». Exit 1 on mismatch.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

from uuid import uuid4

from _sse_result_plain import plain_from_result_payload as _plain_from_result


def _http_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError(f"only http(s) URLs allowed, got: {url!r}")
    return cleaned


def _mint_token(*, base_url: str, user_id: str) -> str:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/auth/dev-token")
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"user_id": user_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("dev-token missing access_token")
    return token


def _stream_turn(*, base_url: str, token: str, thread_id: str, text: str) -> tuple[str, str]:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/intents/process/stream")
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"text": text, "thread_id": thread_id}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    painted: list[str] = []
    final = ""
    with urllib.request.urlopen(req, timeout=300) as resp:
        event_name = "message"
        data_lines: list[str] = []
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith("event:"):
                event_name = line[6:].strip() or "message"
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
                continue
            if line == "" and data_lines:
                blob = "\n".join(data_lines)
                data_lines = []
                try:
                    payload = json.loads(blob)
                except json.JSONDecodeError:
                    event_name = "message"
                    continue
                if not isinstance(payload, dict):
                    event_name = "message"
                    continue
                if event_name in {"answer_delta", "text_delta", "block_delta"}:
                    chunk = payload.get("text") or payload.get("delta") or ""
                    if isinstance(chunk, str) and chunk:
                        if payload.get("replace") is True:
                            painted = [chunk]
                        else:
                            painted.append(chunk)
                if event_name == "result":
                    final = _plain_from_result(payload)
                event_name = "message"
    return ("".join(painted).strip(), final.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)
    user_id = f"smoke-stream-parity-{uuid4().hex[:8]}"
    token = _mint_token(base_url=args.base_url, user_id=user_id)
    thread_id = f"smoke-stream-{uuid4().hex[:10]}"
    failed = 0
    for ask in ("привет", "как у тебя дела"):
        painted, final = _stream_turn(
            base_url=args.base_url,
            token=token,
            thread_id=thread_id,
            text=ask,
        )
        ok = bool(painted) and painted == final
        mark = "OK" if ok else "FAIL"
        print(f"[{mark}] ask={ask!r} painted_chars={len(painted)} final_chars={len(final)}")
        if not ok:
            failed += 1
            print(f"  painted={painted!r}")
            print(f"  final  ={final!r}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        print(f"http error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
