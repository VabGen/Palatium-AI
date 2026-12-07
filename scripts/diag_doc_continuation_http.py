#!/usr/bin/env python
r"""Live HTTP diagnostic: file ask → «а подробнее» through the real API graph.

Uploads a small text attachment, runs two turns on one thread, then scrapes
``palatium-ai-api-1`` logs for turn-2 routing facts:

* ``gate_reason`` (ContextualizerPolicy)
* ``continuation_kind`` / ``rewritten_query``
* ``attachment.sticky_decision``
* worker hop + what the writer saw (``worker_summary`` / formatter hop)

Usage::

    uv run python scripts/diag_doc_continuation_http.py --base-url http://127.0.0.1:8000

Does not mutate env or the working DB schema; only inserts disposable chat rows
under a smoke user id (same class as other HTTP smokes).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from _sse_result_plain import plain_from_envelope as _plain_from_envelope

_API_CONTAINER = "palatium-ai-api-1"
_DOC_BODY = (
    "ДОГОВОР ПОСТАВКИ (синтетика)\n"
    "Стороны: ООО «Альфа» и ООО «Бета».\n"
    "Предмет: поставка комплектующих.\n"
    "Срок поставки: 30 календарных дней.\n"
    "Ответственность за просрочку: 0,1 % в день, но не более 10 % суммы.\n"
    "Спорный суд: Минск.\n"
    "Срок действия: до 31.12.2027.\n"
)


def _http_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError(f"only http(s) URLs allowed, got: {url!r}")
    return cleaned


def _json_request(
    *,
    url: str,
    token: str,
    method: str = "GET",
    body: dict[str, object] | None = None,
    raw: bytes | None = None,
    content_type: str | None = None,
    accept: str | None = None,
    timeout: float = 120,
) -> tuple[int, object]:
    data: bytes | None = None
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = content_type or "application/octet-stream"
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(_http_url(url), data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = resp.read()
        if not payload:
            return resp.status, {}
        try:
            return resp.status, json.loads(payload.decode("utf-8"))
        except json.JSONDecodeError:
            return resp.status, payload.decode("utf-8", errors="replace")


def _mint_token(*, base_url: str, user_id: str) -> str:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/auth/dev-token")
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"user_id": user_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    token = parsed.get("access_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("dev-token missing access_token")
    return token


def _upload_text(*, base_url: str, token: str, thread_id: str, filename: str, text: str) -> str:
    raw = text.encode("utf-8")
    _, init = _json_request(
        url=f"{base_url.rstrip('/')}/api/attachments/init",
        token=token,
        method="POST",
        body={
            "filename": filename,
            "mime_type": "text/plain",
            "size_bytes": len(raw),
            "mode": "attach",
            "thread_id": thread_id,
        },
    )
    if not isinstance(init, dict):
        raise RuntimeError(f"init_upload unexpected: {init!r}")
    attachment_id = str(init["attachment_id"])
    _json_request(
        url=f"{base_url.rstrip('/')}/api/attachments/{attachment_id}/content",
        token=token,
        method="PUT",
        raw=raw,
        content_type="text/plain",
    )
    # Scan/parse may take a moment; poll complete until ready/quarantined.
    deadline = time.monotonic() + 90
    last: object = None
    while time.monotonic() < deadline:
        _, last = _json_request(
            url=f"{base_url.rstrip('/')}/api/attachments/{attachment_id}/complete",
            token=token,
            method="POST",
            body={},
        )
        if isinstance(last, dict):
            status = str(last.get("status") or "")
            if status in {"ready", "quarantined", "scan_failed", "parse_failed"}:
                break
        time.sleep(1.0)
    if not isinstance(last, dict) or str(last.get("status")) != "ready":
        raise RuntimeError(f"attachment not ready: {last!r}")
    return attachment_id


_FORBIDDEN_HEDGES = (
    "обычно содержатся",
    "как правило",
    "обычно содержит",
    "в таких договорах",
    "typically",
    "as a rule",
)


def _file_bound_audit(*, answer: str, file_body: str) -> dict[str, object]:
    """Structural checks: hedge phrases absent; answer tokens mostly in the file."""
    answer_l = answer.casefold()
    hedges = [phrase for phrase in _FORBIDDEN_HEDGES if phrase in answer_l]
    file_tokens = {tok for tok in file_body.casefold().split() if len(tok) >= 4}
    answer_tokens = [tok for tok in answer_l.split() if len(tok) >= 4]
    outside = sorted({tok for tok in answer_tokens if tok not in file_tokens})
    # Allow a small binder vocabulary (headings the model adds without inventing facts).
    binder = {
        "основные",
        "условия",
        "договора",
        "ниже",
        "приведены",
        "детальные",
        "стороны",
        "предмет",
        "срок",
        "поставки",
        "ответственность",
        "разрешение",
        "споров",
        "действие",
        "calendar",
        "days",
        "between",
        "delivery",
        "liability",
        "court",
        "term",
        "parties",
        "subject",
    }
    outside_facts = [tok for tok in outside if tok not in binder]
    return {
        "answer_chars": len(answer),
        "hedge_phrases": hedges,
        "outside_tokens_sample": outside_facts[:24],
        "outside_token_count": len(outside_facts),
        "pass_no_hedges": not hedges,
        "pass_mostly_file_bound": len(outside_facts) <= max(3, len(answer_tokens) // 8),
    }


def _stream_turn(
    *,
    base_url: str,
    token: str,
    thread_id: str,
    text: str,
    attachment_ids: list[str] | None = None,
) -> dict[str, object]:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/intents/process/stream")
    payload: dict[str, object] = {"text": text, "thread_id": thread_id}
    if attachment_ids:
        payload["attachment_ids"] = attachment_ids
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    hops: list[str] = []
    painted: list[str] = []
    result: dict[str, object] = {}
    task_id = ""
    with urllib.request.urlopen(req, timeout=300) as resp:
        event_name = "message"
        data_lines: list[str] = []
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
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
                    frame = json.loads(blob)
                except json.JSONDecodeError:
                    event_name = "message"
                    continue
                if not isinstance(frame, dict):
                    event_name = "message"
                    continue
                if event_name == "hop":
                    hop = frame.get("hop") or frame.get("name") or frame.get("node")
                    if isinstance(hop, str) and hop:
                        hops.append(hop)
                if event_name in {"answer_delta", "text_delta", "block_delta"}:
                    chunk = frame.get("text") or frame.get("delta") or ""
                    if isinstance(chunk, str) and chunk:
                        if frame.get("replace") is True:
                            painted = [chunk]
                        else:
                            painted.append(chunk)
                if event_name == "result":
                    nested = frame.get("result")
                    if isinstance(nested, dict):
                        result = nested
                    task = frame.get("task_id")
                    if isinstance(task, str):
                        task_id = task
                    elif isinstance(nested, dict) and isinstance(nested.get("task_id"), str):
                        task_id = nested["task_id"]
                event_name = "message"
    return {
        "task_id": task_id,
        "hops": hops,
        "painted": "".join(painted).strip(),
        "final": _plain_from_envelope(result),
        "status": result.get("status"),
        "agent_role": result.get("agent_role"),
        "result": result,
    }


_ANSI_RE = __import__("re").compile(r"\x1b\[[0-9;]*m")


def _parse_console_log_line(line: str) -> dict[str, object] | None:
    """Best-effort parse of structlog console lines (``event key=value`` + optional payload=)."""
    import ast

    line = _ANSI_RE.sub("", line)
    marker = " payload="
    payload: dict[str, object] = {}
    if marker in line:
        raw = line.split(marker, 1)[1]
        # payload is a Python dict repr; prefer literal_eval over JSON.
        try:
            depth = 0
            cut = -1
            for idx, ch in enumerate(raw):
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cut = idx + 1
                        break
            blob = raw[:cut] if cut > 0 else raw
            parsed = ast.literal_eval(blob)
            if isinstance(parsed, dict):
                payload = parsed
        except SyntaxError, ValueError:
            payload = {}
    # Event name sits after the level bracket: ``[info     ] event_name …``
    event = ""
    bracket = line.find("] ")
    if bracket >= 0:
        rest = line[bracket + 2 :]
        event = rest.split(None, 1)[0] if rest.strip() else ""
    # Flatten a few top-level key=value tokens that structlog also prints.
    for key in (
        "gate_reason",
        "continuation_kind",
        "rewritten_query",
        "rehydrate_source",
        "rehydrate_reason",
        "attachment_count",
        "phase",
        "invoke_llm",
        "refers_to_prior",
        "task_kind",
        "reason",
        "worker_kind",
        "selected_strategy",
        "routing_reasoning",
    ):
        token = f" {key}="
        if token in f" {line}" and key not in payload:
            # crude take until next space-key or end; strings may be quoted
            start = line.find(f"{key}=")
            if start < 0:
                continue
            start += len(key) + 1
            if start < len(line) and line[start] in "'\"":
                quote = line[start]
                end = line.find(quote, start + 1)
                if end > start:
                    payload[key] = line[start + 1 : end]
            else:
                end = start
                while end < len(line) and not line[end].isspace():
                    end += 1
                payload[key] = line[start:end]
    if not event and not payload:
        return None
    if event:
        payload.setdefault("event", event)
    return payload


def _docker_logs_since(*, since_iso: str, task_id: str) -> list[dict[str, object]]:
    """Pull structured facts for one task from the API container console logs."""
    cmd = [
        "docker",
        "logs",
        "--since",
        since_iso,
        _API_CONTAINER,
    ]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed docker argv, no shell
            cmd,
            check=False,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [{"_error": f"docker logs failed: {exc}"}]
    rows: list[dict[str, object]] = []
    for blob in (completed.stdout, completed.stderr):
        if not blob:
            continue
        text = blob.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if task_id not in line:
                continue
            parsed = _parse_console_log_line(line)
            if parsed is not None:
                rows.append(parsed)
    return rows


def _pick_events(rows: list[dict[str, object]], *event_names: str) -> list[dict[str, object]]:
    wanted = set(event_names)
    out: list[dict[str, object]] = []
    for row in rows:
        event = row.get("event") or row.get("msg") or row.get("message")
        if isinstance(event, str) and event in wanted:
            out.append(row)
    return out


def _summarize_turn2(rows: list[dict[str, object]], turn: dict[str, object]) -> dict[str, object]:
    sticky = _pick_events(rows, "attachment.sticky_decision")
    # Contextualizer debug / policy events may use several names across builds.
    gate_rows = [
        row
        for row in rows
        if "gate_reason" in row
        or str(row.get("event") or "").startswith("contextualizer")
        or str(row.get("event") or "") == "context.enricher.continuation"
    ]
    rewrite_rows = [row for row in rows if "rewritten_query" in row or "continuation_kind" in row]
    formatter_rows = _pick_events(
        rows,
        "formatter.schema_first.social_plaintext",
        "formatter.worker_writer",
        "formatter.meta_answer_blocked",
        "formatter.meta_answer_kept",
    )
    hops_raw = turn.get("hops", [])
    worker_hops = [h for h in hops_raw if isinstance(h, str)] if isinstance(hops_raw, list) else []
    return {
        "task_id": turn.get("task_id"),
        "sse_hops": worker_hops,
        "status": turn.get("status"),
        "agent_role": turn.get("agent_role"),
        "painted_chars": len(str(turn.get("painted") or "")),
        "final_chars": len(str(turn.get("final") or "")),
        "final_full": str(turn.get("final") or ""),
        "final_preview": str(turn.get("final") or "")[:240],
        "sticky_decision": [
            {
                "rehydrate_source": row.get("rehydrate_source"),
                "rehydrate_reason": row.get("rehydrate_reason"),
                "attachment_count": row.get("attachment_count"),
            }
            for row in sticky
        ],
        "gate_reason_samples": [
            {
                "event": row.get("event") or row.get("msg"),
                "gate_reason": row.get("gate_reason"),
                "phase": row.get("phase"),
                "invoke_llm": row.get("invoke_llm"),
                "continuation_kind": row.get("continuation_kind"),
                "rewritten_query": row.get("rewritten_query"),
            }
            for row in gate_rows[:8]
        ],
        "rewrite_samples": [
            {
                "event": row.get("event") or row.get("msg"),
                "continuation_kind": row.get("continuation_kind"),
                "rewritten_query": (str(row.get("rewritten_query") or "")[:240] or None),
                "refers_to_prior": row.get("refers_to_prior"),
                "task_kind": row.get("task_kind"),
            }
            for row in rewrite_rows[:8]
        ],
        "formatter_events": [
            {"event": row.get("event") or row.get("msg"), **{k: row.get(k) for k in ("reason", "path", "outcome") if k in row}}
            for row in formatter_rows[:8]
        ],
        "log_event_names": sorted(
            {str(row.get("event") or row.get("msg") or "") for row in rows if (row.get("event") or row.get("msg"))}
        )[:40],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--out",
        default="",
        help="optional JSON report path (default: artifacts/writer-tier/diag-doc-continuation-*.json)",
    )
    args = parser.parse_args(argv)
    user_id = f"diag-doc-cont-{uuid4().hex[:8]}"
    thread_id = f"diag-doc-{uuid4().hex[:10]}"
    token = _mint_token(base_url=args.base_url, user_id=user_id)
    filename = f"dogovor-{uuid4().hex[:6]}.txt"
    attachment_id = _upload_text(
        base_url=args.base_url,
        token=token,
        thread_id=thread_id,
        filename=filename,
        text=_DOC_BODY,
    )
    print(f"uploaded attachment_id={attachment_id} thread_id={thread_id}")
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    turn1 = _stream_turn(
        base_url=args.base_url,
        token=token,
        thread_id=thread_id,
        text=f"Что в файле {filename}? Кратко по пунктам, только факты из текста.",
        attachment_ids=[attachment_id],
    )
    print(
        f"turn1 task_id={turn1.get('task_id')} status={turn1.get('status')} "
        f"hops={turn1.get('hops')} final_chars={len(str(turn1.get('final') or ''))}"
    )
    turn2 = _stream_turn(
        base_url=args.base_url,
        token=token,
        thread_id=thread_id,
        text="а подробнее",
        attachment_ids=None,
    )
    print(
        f"turn2 task_id={turn2.get('task_id')} status={turn2.get('status')} "
        f"hops={turn2.get('hops')} final_chars={len(str(turn2.get('final') or ''))}"
    )
    rows = _docker_logs_since(since_iso=since, task_id=str(turn2.get("task_id") or ""))
    turn2_summary = _summarize_turn2(rows, turn2)
    turn2_summary["file_bound_audit"] = _file_bound_audit(
        answer=str(turn2.get("final") or ""),
        file_body=_DOC_BODY,
    )
    summary = {
        "user_id": user_id,
        "thread_id": thread_id,
        "attachment_id": attachment_id,
        "filename": filename,
        "doc_body": _DOC_BODY,
        "turn1": {
            "task_id": turn1.get("task_id"),
            "status": turn1.get("status"),
            "hops": turn1.get("hops"),
            "final_full": str(turn1.get("final") or ""),
            "final_preview": str(turn1.get("final") or "")[:240],
        },
        "turn2": turn2_summary,
        "turn2_log_row_count": len(rows),
    }
    out_path = (
        Path(args.out)
        if args.out
        else Path(f"artifacts/writer-tier/diag-doc-continuation-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        print(f"http error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
