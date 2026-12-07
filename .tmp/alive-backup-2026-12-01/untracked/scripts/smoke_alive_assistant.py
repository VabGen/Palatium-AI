"""Live smoke: alive assistant paths against compose API (:8000).

Covers social → stated profile → identity ask → history follow-up, and checks
that consecutive answers are not identical copies of prior context.

Usage:
  uv run python scripts/smoke_alive_assistant.py
  uv run python scripts/smoke_alive_assistant.py --base-url http://127.0.0.1:8000
  uv run python scripts/smoke_alive_assistant.py --metrics-url http://127.0.0.1:8000/metrics
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request

from uuid import uuid4

_ANSWER_PATH_RE = re.compile(
    r'^palatium_answer_path_total\{path="(?P<path>[^"]+)"\}\s+(?P<value>[0-9.eE+-]+)\s*$',
    re.MULTILINE,
)

#: Live path checks: identity/history first, then shared-activity cities continuity.
_SMOKE_SCRIPT: tuple[tuple[str, str], ...] = (
    ("привет", "social"),
    ("я живу в Минске", "stated_location"),
    ("как меня зовут?", "identity_ask"),
    ("о чём мы говорили?", "history"),
    ("как дела?", "social_followup"),
    ("давай в города, я начинаю: Москва", "cities_open"),
    ("Астрахань", "cities_move"),
    ("тебе на н", "cities_cue"),
)


def _http_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError(f"only http(s) URLs allowed, got: {url!r}")
    return cleaned


def _mint_dev_token(*, base_url: str, user_id: str) -> str:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/auth/dev-token")
    payload = json.dumps({"user_id": user_id}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError("dev-token response missing access_token")
    return token


def _post_intent(*, base_url: str, text: str, thread_id: str, token: str) -> dict[str, object]:
    endpoint = _http_url(f"{base_url.rstrip('/')}/api/intents/process")
    payload = json.dumps({"text": text, "thread_id": thread_id}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError(f"unexpected response type: {type(data)}")
    return data


def _blocks_text(result: dict[str, object]) -> str:
    """Flatten ContentDocument paragraph/heading text for equality checks."""
    output = result.get("output")
    if not isinstance(output, dict):
        return ""
    blocks = output.get("blocks")
    if not isinstance(blocks, list):
        return ""
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
            continue
        body = block.get("body")
        if isinstance(body, str) and body.strip():
            parts.append(body.strip())
    return "\n".join(parts)


def _summarize(result: dict[str, object]) -> dict[str, object]:
    text = _blocks_text(result)
    return {
        "status": result.get("status"),
        "agent_role": result.get("agent_role"),
        "error": result.get("error"),
        "chars": len(text),
        "preview": text[:240],
    }


def _fetch_answer_paths(metrics_url: str) -> dict[str, float]:
    endpoint = _http_url(metrics_url)
    req = urllib.request.Request(endpoint, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    out: dict[str, float] = {}
    for match in _ANSWER_PATH_RE.finditer(body):
        out[match.group("path")] = float(match.group("value"))
    return out


def main() -> int:
    """Run a short alive script and report path/metric signals."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--metrics-url",
        default="",
        help="Optional Prometheus text scrape (default: <base-url>/metrics).",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    metrics_url = (args.metrics_url or f"{base}/metrics").strip()
    thread_id = f"smoke-alive-{uuid4().hex[:8]}"
    user_id = f"user-alive-{uuid4().hex[:8]}"

    turns: list[tuple[str, dict[str, object]]] = []
    try:
        print(f"thread_id={thread_id} user_id={user_id}", flush=True)
        before_paths = _fetch_answer_paths(metrics_url)
        print(f"metrics.before_paths={json.dumps(before_paths, ensure_ascii=False)}", flush=True)
        token = _mint_dev_token(base_url=base, user_id=user_id)
        for text, label in _SMOKE_SCRIPT:
            result = _post_intent(base_url=base, text=text, thread_id=thread_id, token=token)
            turns.append((label, result))
            print(f"turn.{label}={json.dumps(_summarize(result), ensure_ascii=False)}", flush=True)
        after_paths = _fetch_answer_paths(metrics_url)
        print(f"metrics.after_paths={json.dumps(after_paths, ensure_ascii=False)}", flush=True)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code}: {detail[:500]}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"API unavailable at {base}: {exc}", file=sys.stderr)
        print("Start compose (scripts/dev-up.ps1) and retry.", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 — smoke boundary
        print(f"smoke-alive failed: {exc}", file=sys.stderr)
        return 1

    texts = [_blocks_text(result) for _, result in turns]
    labels = [label for label, _ in turns]
    by_label = {label: text for label, text in zip(labels, texts, strict=True)}
    failures: list[str] = []
    if any(not text.strip() for text in texts):
        failures.append("empty_answer")
    # Consecutive social/history answers must not be byte-identical (wrong-context defect).
    for left, right, pair in (
        (by_label["social"], by_label["social_followup"], "social↔followup"),
        (by_label["history"], by_label["social_followup"], "history↔followup"),
    ):
        if left.strip() and right.strip() and left.strip() == right.strip():
            failures.append(f"identical_answers:{pair}")

    identity = by_label["identity_ask"].casefold()
    if "палатиум" in identity or "palatium" in identity:
        failures.append("identity_persona_leak")

    # History ask must recount the thread, not pivot to an open name slot.
    history = by_label["history"].casefold()
    if "зовут" in history or "обращаться" in history or "your name" in history:
        failures.append("history_name_pivot")

    # Cities: no profile location as the opening move, no identity card, no bare echo.
    cities_open = by_label["cities_open"].casefold().rstrip(".")
    if cities_open == "минск" or cities_open.startswith("отлично, минск"):
        failures.append("cities_profile_location_as_move")
    for label in ("cities_move", "cities_cue"):
        reply = by_label[label].strip()
        folded = reply.casefold()
        if "зовут" in folded or "your name is" in folded:
            failures.append(f"cities_identity_hijack:{label}")
        user_move = next(text for text, name in _SMOKE_SCRIPT if name == label)
        if reply.casefold().rstrip(".") == user_move.casefold():
            failures.append(f"cities_echo:{label}")
    # Bare move must advance with a contribution — not the echo-repair refusal chrome.
    move = by_label["cities_move"].casefold()
    if "не буду повторять" in move or "won't repeat" in move or "не повторю" in move:
        failures.append("cities_move_refusal_instead_of_contribution")
    # User-stated next-step cue in the ask («тебе на н») — honor that constraint.
    # Not a game engine: the letter is in user_text, not inferred from city lists.
    cue = by_label["cities_cue"].lstrip()
    if cue and cue[0].casefold() not in {"н", "n"}:
        failures.append("cities_cue_user_constraint_miss")

    delta = {
        path: after_paths.get(path, 0.0) - before_paths.get(path, 0.0)
        for path in sorted(set(before_paths) | set(after_paths))
        if abs(after_paths.get(path, 0.0) - before_paths.get(path, 0.0)) > 1e-9
    }
    report = {
        "thread_id": thread_id,
        "user_id": user_id,
        "turns": {label: _summarize(result) for label, result in turns},
        "answer_path_delta": delta,
        "failures": failures,
        "ok": not failures,
        "note": (
            "answer_path_delta empty ⇒ rebuild api (metric not in image). "
            "MAGMA edges deferred (ADR 0027)."
            if not delta
            else "MAGMA edges deferred (ADR 0027)."
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not failures else 3


if __name__ == "__main__":
    raise SystemExit(main())
