#!/usr/bin/env python
r"""Read-only harness audit (H0): verify the instruments before trusting the numbers.

Contract
--------
* **No writes.** The script reads a container log (or a log file), ``/metrics``, Redis
  and Postgres checkpoints. It creates no branch, no row and no metric.
* Every table carries ``source`` / ``scope`` / ``window`` / ``collected_at`` /
  ``row_count``. A missing source becomes a row with ``status=source_unavailable``
  and the reason — never a silent skip and never a zero that reads like a measurement
  (constitution I7: no verdict without data).
* ``--out-md`` is the tracked aggregate: identifiers only, no user utterances, no
  document quotes. ``--out-json`` is the gitignored raw layer and may hold hex and
  first bytes.
* Sums are not added across sources and windows: each row names its own window.

Why the script exists
---------------------
Three instruments were observed disagreeing with the state they claim to describe
(``palatium_worker_execution_total{status="success"}=32`` with zero
``palatium_worker_evidence_total`` series; ``agent.turn.reasoning`` printing
``worker_status`` from ``AgentOutput``; ``task_id=<phone>``). The audit answers
"which instrument is lying, and how would we know" before any fix is written.

Usage
-----
    uv run python scripts/audit_harness.py \\
        --from-docker palatium-ai-api-1 \\
        --metrics-url http://127.0.0.1:8000/metrics \\
        --redis-url "$AUDIT_REDIS_URL" \\
        --pg-dsn "$AUDIT_PG_DSN" \\
        --out-json artifacts/harness-audit-2026-11-20.json \\
        --out-md docs/audit/harness-audit-2026-11-20.md

    # offline gate (no docker, no DB): one log file in, report out
    uv run python scripts/audit_harness.py --from-file api.log --out-md report.md
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTAINER = "palatium-ai-api-1"
DEFAULT_METRICS_URL = "http://127.0.0.1:8000/metrics"
#: Connection targets come from the environment, never from a literal: this file is
#: committed and ``--out-md`` lands in git, so a DSN with a password in the source
#: would be a permanent secret in history. Unset → ``source_unavailable``.
_PG_DSN_ENV = "AUDIT_PG_DSN"
_REDIS_URL_ENV = "AUDIT_REDIS_URL"
#: Any ``scheme://user:password@host`` — the last line of defence for third-party
#: exception text we do not control (psycopg/redis may echo the target).
_URL_USERINFO = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@")


def _env_default(name: str) -> str | None:
    """Connection default from the environment; blank counts as unset (fail closed)."""
    value = (os.environ.get(name) or "").strip()
    return value or None


def _safe_url(url: str | None) -> str:
    """Scheme + host:port + path only.

    ``Source.detail`` and the tracked markdown are committed artefacts, so userinfo
    (the password) and any query string are dropped rather than masked:
    a masked secret is still a secret to lose.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparseable-url>"
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _safe_exc_detail(exc: BaseException, *, target: str | None = None) -> str:
    """Exception type plus text with every ``user:password@`` span removed.

    Provider errors are diagnostic material, not ours to trust: psycopg/redis echo
    the connection target, so the raw DSN and a generic userinfo regex are applied
    before the text reaches ``meta``/stdout.
    """
    text = f"{type(exc).__name__}: {exc}"
    if target and target in text:
        text = text.replace(target, _safe_url(target))
    return _URL_USERINFO.sub(r"\1", text)


_REDACTION_TOKEN = re.compile(r"<(?:phone|email|card|snils|passport|inn|account|secret|token|money)>", re.IGNORECASE)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b", re.IGNORECASE)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_CONSOLE_LINE = re.compile(r"^(?P<ts>\S+)\s+\[(?P<level>[a-z]+)\s*\]\s+(?P<body>.*)$")
_FIELD_START = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=")
#: First ``key=`` token at the start of the padded field column. ConsoleRenderer pads
#: the event name to 30 chars, so everything before this token *is* the event name —
#: including multi-word names (``Embedding request``) that carry no dot.
_FIRST_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
#: A record boundary is a timestamp glued to another record: either directly followed
#: by a level bracket or separated by the duplicated-handler ``|``. Splitting on these
#: (not on ``\n``) keeps records that a duplicated console handler welded together.
_ISO_TS = r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
_CLOCK_TS = r"\d{2}:\d{2}:\d{2}(?:[.,]\d+)?"
_LEVEL_BRACKET = r"\[(?:trace|debug|info|warning|warn|error|critical|exception)\s*\]"
_RECORD_BOUNDARY = re.compile(rf"(?:{_ISO_TS}|{_CLOCK_TS})\s*(?=\||{_LEVEL_BRACKET})", re.IGNORECASE)
#: Instrument events whose name is plain words, not a dotted path. Enumerated on
#: purpose: the audit may only keep a dotless name it can name from the source.
_WORD_EVENTS = frozenset({"Embedding request", "Embedding response received", "Embedding request failed"})
_MOJIBAKE = ("Ð", "Ñð", "â€", "Ã")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")


# ── data types ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Event:
    """One log event: name plus flat key=value fields (``payload`` kept nested)."""

    ts: datetime | None
    level: str
    name: str
    fields: dict[str, object]
    origin: str = "log"


@dataclass(frozen=True, slots=True)
class MetricSample:
    name: str
    labels: dict[str, str]
    value: float


@dataclass(slots=True)
class Source:
    """Availability of one input. ``ok`` is the only status that may be counted."""

    key: str
    status: str
    detail: str = ""

    @property
    def available(self) -> bool:
        return self.status == "ok"


@dataclass(slots=True)
class Table:
    key: str
    title: str
    source: str
    scope: str
    window: str
    collected_at: str
    status: str = "ok"
    detail: str = ""
    columns: tuple[str, ...] = ()
    rows: list[dict[str, object]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    data: dict[str, object] = field(default_factory=dict)

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "title": self.title,
            "source": self.source,
            "scope": self.scope,
            "window": self.window,
            "collected_at": self.collected_at,
            "status": self.status,
            "detail": self.detail,
            "row_count": self.row_count,
            "columns": list(self.columns),
            "rows": self.rows,
            "notes": self.notes,
            "data": self.data,
        }


def _unavailable(key: str, title: str, source: str, scope: str, *, detail: str, collected_at: str) -> Table:
    return Table(
        key=key,
        title=title,
        source=source,
        scope=scope,
        window="n/a",
        collected_at=collected_at,
        status="source_unavailable",
        detail=detail,
        columns=("status", "reason"),
        rows=[{"status": "source_unavailable", "reason": detail}],
    )


# ── small helpers ────────────────────────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _text(value: object) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    return rendered or None


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return None
    return None


def _float(value: object) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    return None


def _pct(part: int, total: int) -> str:
    if total <= 0:
        return "n/a"
    return f"{part * 100 / total:.1f}%"


def _ms_between(newer: datetime | None, older: datetime | None) -> int | None:
    if newer is None or older is None:
        return None
    return int(abs((newer - older).total_seconds()) * 1000)


def _get(ev: Event, key: str) -> object:
    """Top-level field, falling back to the nested ``payload`` mapping."""
    if key in ev.fields:
        return ev.fields[key]
    payload = ev.fields.get("payload")
    if isinstance(payload, dict):
        return payload.get(key)
    return None


def _s(ev: Event, key: str) -> str | None:
    return _text(_get(ev, key))


def _n(ev: Event, key: str) -> int | None:
    return _int(_get(ev, key))


def _b(ev: Event, key: str) -> bool | None:
    """Tri-state boolean: absent is None so a caller can fall back to recomputing it."""
    value = _get(ev, key)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        folded = value.strip().casefold()
        if folded in {"true", "yes", "1"}:
            return True
        if folded in {"false", "no", "0"}:
            return False
    return None


def _f(ev: Event, key: str) -> float | None:
    return _float(_get(ev, key))


def _turn(ev: Event) -> str | None:
    """Turn identity of an event: ``turn_id`` (contextvar) with ``task_id`` fallback.

    ``agent.turn.reasoning``/``agent.worker.execution`` carry ``turn_id`` only; the
    checkpoint key is ``execution.task_id``, and ``bind_turn_log_context`` sets
    ``turn_id == task_id`` — so this is the honest join, not a guess (040).
    """
    return _s(ev, "turn_id") or _s(ev, "task_id")


def _only(events: list[Event], name: str) -> list[Event]:
    return [ev for ev in events if ev.name == name]


def _as_dict(value: object) -> dict[str, object]:
    """Narrow an untyped source payload to a mapping without pretending it is typed."""
    return {str(key): item for key, item in value.items()} if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


# ── log parsing ──────────────────────────────────────────────────────────────────


def _split_fields(text: str) -> dict[str, object]:
    """Split a structlog console tail into fields, respecting quotes and brackets.

    Values are Python ``repr`` literals for dicts/lists (``payload={...}``), and bare
    text otherwise. A bare text value ends at the next `` key=`` boundary at depth 0.
    """
    fields: dict[str, object] = {}
    depth = 0
    quote = ""
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in "'\"":
            quote = char
        elif char in "{[(":
            depth += 1
        elif char in "}])":
            depth = max(0, depth - 1)
        elif depth == 0 and char == " ":
            match = _FIELD_START.match(text, index + 1)
            if match is not None:
                _store_field(fields, text[start:index])
                start = index + 1
                index = match.start()
                continue
        index += 1
    _store_field(fields, text[start:])
    return fields


def _store_field(fields: dict[str, object], chunk: str) -> None:
    stripped = chunk.strip()
    if not stripped or "=" not in stripped:
        return
    key, _, raw = stripped.partition("=")
    key = key.strip()
    if not key:
        return
    fields[key] = _literal(raw)


def _literal(raw: str) -> object:
    text = raw.strip()
    if not text:
        return ""
    head = text[0]
    if head in "{[( '\"" or text in {"None", "True", "False"} or _NUMBER.match(text):
        try:
            return ast.literal_eval(text)
        except ValueError, SyntaxError:
            return text
    return text


def _parse_timestamp(raw: object) -> datetime | None:
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=UTC)
        except OSError, ValueError:
            return None
    text = _text(raw)
    if text is None:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _split_name(body: str) -> tuple[str, str]:
    """Split the padded event name from the ``key=value`` tail.

    ``structlog``'s ConsoleRenderer pads the event to 30 characters and then appends
    fields; the first ``key=`` token is therefore the boundary. A dotless, fieldless
    line (``Application startup complete.``) comes back as one name and is filtered by
    the caller.
    """
    match = _FIRST_FIELD.search(body)
    if match is None or match.start() == 0:
        return body.strip(), ""
    return body[: match.start()].strip(), body[match.start() :]


def _is_event_name(name: str) -> bool:
    if not name:
        return False
    if name in _WORD_EVENTS:
        return True
    return "." in name and not name.endswith(".")


def split_glued_records(line: str) -> list[str]:
    r"""One physical line → one record per embedded timestamp.

    A duplicated handler writes ``record1record2`` with no ``\n``; a docker prefix can
    add a second timestamp. Both are recoverable by cutting *before* every timestamp
    that is followed by a level bracket or a ``|``. The first record is not cut.
    """
    cleaned = line.strip()
    if not cleaned:
        return []
    parts: list[str] = []
    if cleaned.startswith("{") and "}{" in cleaned:
        parts = [chunk + "}" for chunk in cleaned.split("}{")]
        parts[0] = cleaned.split("}{")[0] + "}"
        parts[-1] = parts[-1] if parts[-1].endswith("}") else parts[-1] + "}"
        return [part for part in parts if part.strip()]
    boundaries = [match.start() for match in _RECORD_BOUNDARY.finditer(cleaned) if match.start() > 0]
    if not boundaries:
        return [cleaned]
    previous = 0
    for boundary in boundaries:
        segment = cleaned[previous:boundary].strip().strip("|").strip()
        if segment:
            parts.append(segment)
        previous = boundary
    tail = cleaned[previous:].strip().strip("|").strip()
    if tail:
        parts.append(tail)
    return parts


def parse_line(line: str) -> Event | None:
    """One log line → ``Event``; unknown/blank lines are not events (counted separately)."""
    cleaned = _ANSI.sub("", line).rstrip()
    if not cleaned.strip():
        return None
    if cleaned.lstrip().startswith("{"):
        return _parse_json_line(cleaned.strip())
    match = _CONSOLE_LINE.match(cleaned)
    if match is None:
        return None
    name, rest = _split_name(match.group("body"))
    if not _is_event_name(name):
        # Uvicorn/access noise: not a harness event.
        return None
    return Event(
        ts=_parse_timestamp(match.group("ts")),
        level=match.group("level"),
        name=name,
        fields=_split_fields(rest),
    )


def _parse_json_line(raw: str) -> Event | None:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    name = payload.get("event") or payload.get("message")
    if not isinstance(name, str) or not name:
        return None
    fields = {key: value for key, value in payload.items() if key not in {"event", "timestamp", "level", "logger"}}
    return Event(
        ts=_parse_timestamp(payload.get("timestamp")),
        level=str(payload.get("level") or "info").lower(),
        name=name,
        fields=fields,
    )


def parse_log(lines: list[str]) -> tuple[list[Event], int]:
    events: list[Event] = []
    skipped = 0
    for line in lines:
        records = split_glued_records(line)
        if not records:
            continue
        parsed = 0
        for record in records:
            event = parse_line(record)
            if event is None:
                continue
            events.append(event)
            parsed += 1
        if parsed == 0 and line.strip():
            skipped += 1
    return events, skipped


# ── source collectors ────────────────────────────────────────────────────────────


def read_docker_logs(container: str) -> tuple[list[str], Source]:
    """Container stdout+stderr via the docker CLI. Read-only."""
    try:
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell, operator names the container
            ["docker", "logs", container],  # noqa: S607 — `docker` resolves via PATH on purpose
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], Source("docker", "source_unavailable", f"docker logs failed: {type(exc).__name__}: {exc}")
    if proc.returncode != 0:
        reason = (proc.stderr or "").strip().splitlines()
        return [], Source(
            "docker", "source_unavailable", f"docker logs exit={proc.returncode}: {reason[-1] if reason else 'no stderr'}"
        )
    lines = (proc.stdout or "").splitlines()
    return lines, Source("docker", "ok", f"container={container} lines={len(lines)}")


def read_log_file(path: Path) -> tuple[list[str], Source]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [], Source("file", "source_unavailable", f"{path}: {type(exc).__name__}: {exc}")
    lines = text.splitlines()
    return lines, Source("file", "ok", f"path={path} lines={len(lines)}")


_METRIC_LINE = re.compile(r"^(?P<name>[A-Za-z_:][A-Za-z0-9_:]*)(?:\{(?P<labels>[^}]*)\})?\s+(?P<value>[-+0-9.eE]+|NaN|[+-]Inf)$")
_LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')


def read_metrics(url: str) -> tuple[list[MetricSample], Source]:
    safe_url = _safe_url(url)
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            body = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return [], Source("metrics", "source_unavailable", f"{safe_url}: {_safe_exc_detail(exc, target=url)}")
    samples: list[MetricSample] = []
    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        match = _METRIC_LINE.match(line)
        if match is None:
            continue
        try:
            value = float(match.group("value"))
        except ValueError:
            continue
        labels = {key: val for key, val in _LABEL.findall(match.group("labels") or "")}
        samples.append(MetricSample(match.group("name"), labels, value))
    return samples, Source("metrics", "ok", f"url={safe_url} series={len(samples)}")


def read_redis(url: str, day: str) -> tuple[dict[str, object], Source]:
    safe_url = _safe_url(url)
    try:
        import redis
    except ImportError as exc:
        return {}, Source("redis", "source_unavailable", f"redis client missing: {exc}")
    try:
        client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=10)
        keys = sorted(str(key) for key in client.scan_iter(match=f"cost:*:{day}", count=500))
        payload: dict[str, object] = {"keys": keys, "hashes": {}, "day": day}
        hashes: dict[str, dict[str, float]] = {}
        for key in keys:
            raw = client.hgetall(key)
            hashes[key] = {str(name): float(value) for name, value in raw.items()}
        payload["hashes"] = hashes
        client.close()
    except Exception as exc:  # noqa: BLE001 — boundary: any client/network error is "source unavailable"
        return {}, Source("redis", "source_unavailable", f"{safe_url}: {_safe_exc_detail(exc, target=url)}")
    return payload, Source("redis", "ok", f"url={safe_url} day={day} keys={len(keys)}")


def read_postgres(dsn: str, limit: int) -> tuple[dict[str, object], Source]:
    """Scratchpad rows + checkpoint executions, decoded by the platform serializer.

    The connection is opened read-only: the audit measures the platform tables and must
    not be able to mutate them even if a query is wrong. Errors and the success detail
    carry ``_safe_url(dsn)``, never the raw target (S-01).
    """
    safe_dsn = _safe_url(dsn)
    facts: dict[str, object] = {}
    try:
        import psycopg
    except ImportError as exc:
        return {}, Source("postgres", "source_unavailable", f"psycopg missing: {exc}")
    try:
        with psycopg.connect(dsn, connect_timeout=10) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("select count(*) from checkpoints")
                facts["checkpoints_total"] = int(cur.fetchone()[0])  # type: ignore[index]
                facts["scratchpad"] = _scratchpad_facts(cur)
    except Exception as exc:  # noqa: BLE001 — boundary
        return {}, Source("postgres", "source_unavailable", f"{safe_dsn}: {_safe_exc_detail(exc, target=dsn)}")
    checkpoints, note = _load_checkpoints(dsn, limit)
    facts["checkpoints_scanned"] = checkpoints
    facts["checkpoints_note"] = note
    return facts, Source("postgres", "ok", f"dsn={safe_dsn} limit={limit} {note}")


def _scratchpad_facts(cur: Any) -> dict[str, object]:
    query = """
        select
          count(*) as rows,
          count(distinct user_id) as users,
          count(*) filter (where jsonb_typeof((value->>'slots_json')::jsonb) = 'array') as array_rows,
          count(*) filter (where jsonb_typeof((value->>'slots_json')::jsonb) = 'string') as double_encoded_rows,
          coalesce(sum(case when jsonb_typeof((value->>'slots_json')::jsonb) = 'array'
                            then jsonb_array_length((value->>'slots_json')::jsonb) else 0 end), 0) as slots_total,
          coalesce(max(case when jsonb_typeof((value->>'slots_json')::jsonb) = 'array'
                            then jsonb_array_length((value->>'slots_json')::jsonb) else 0 end), 0) as slots_max
        from memory.entries
        where entry_key = 'session_scratchpad'
    """
    cur.execute(query)
    row = cur.fetchone() or ()
    names = ("rows", "users", "array_rows", "double_encoded_rows", "slots_total", "slots_max")
    facts: dict[str, object] = {name: int(value or 0) for name, value in zip(names, row, strict=False)}
    cur.execute("select count(*) from memory.entries")
    entries_total = cur.fetchone()
    facts["entries_total"] = int(entries_total[0]) if entries_total is not None else 0
    cur.execute("select count(*) from memory.entries where entry_key = 'session_scratchpad'")
    by_key = cur.fetchone()
    facts["scratchpad_rows_by_key"] = int(by_key[0]) if by_key is not None else 0
    return facts


def _load_checkpoints(dsn: str, limit: int) -> tuple[list[dict[str, object]], str]:
    try:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.conninfo import make_conninfo
    except ImportError as exc:
        return [], f"checkpoint decoder unavailable: {exc}"
    rows: list[dict[str, object]] = []
    try:
        # ``PostgresSaver`` opens its own connection, so ``conn.read_only`` cannot be set
        # here: the read-only flag has to travel in the conninfo itself (S-01).
        read_only_dsn = make_conninfo(dsn, options="-c default_transaction_read_only=on")
        with PostgresSaver.from_conn_string(read_only_dsn) as saver:
            for item in saver.list(None, limit=limit):
                values = item.checkpoint.get("channel_values", {})
                execution = values.get("execution")
                configurable = item.config.get("configurable") or {}
                rows.append(
                    {
                        "thread_id": str(values.get("thread_id") or configurable.get("thread_id") or ""),
                        "task_id": str(values.get("task_id") or ""),
                        "ts": str(item.checkpoint.get("ts") or ""),
                        "execution": _execution_fact(execution),
                    },
                )
    except Exception as exc:  # noqa: BLE001 — boundary: checkpoint decode errors are data, not a crash
        return rows, f"checkpoint decode stopped after {len(rows)}: {_safe_exc_detail(exc, target=dsn)}"
    return rows, f"decoded={len(rows)}"


def _execution_fact(execution: object) -> dict[str, object] | None:
    if execution is None:
        return None
    if isinstance(execution, dict):
        measured = execution.get("worker_result")
        return {
            "status": execution.get("status"),
            "worker_kind": execution.get("worker_kind"),
            "has_worker_result": measured is not None,
            "findings": len(measured.get("findings") or ()) if isinstance(measured, dict) else None,
            "task_id": execution.get("task_id"),
        }
    measured = getattr(execution, "worker_result", None)
    findings = getattr(measured, "findings", None) if measured is not None else None
    return {
        "status": getattr(execution, "status", None),
        "worker_kind": getattr(execution, "worker_kind", None),
        "has_worker_result": measured is not None,
        "findings": len(findings) if findings is not None else None,
        "task_id": str(getattr(execution, "task_id", "") or ""),
    }


# ── static code facts ────────────────────────────────────────────────────────────


def getattr_inventory(path: Path) -> list[dict[str, object]]:
    """Every ``getattr(<target>, "name", default)`` in a module, with its literal default."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rows: list[dict[str, object]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "getattr":
            continue
        if len(node.args) < 2:
            continue
        target = ast.unparse(node.args[0])
        attribute_node = node.args[1]
        attribute = (
            attribute_node.value
            if isinstance(attribute_node, ast.Constant) and isinstance(attribute_node.value, str)
            else ast.unparse(attribute_node)
        )
        default_node = node.args[2] if len(node.args) > 2 else None
        default = ast.unparse(default_node) if default_node is not None else "<raises>"
        rows.append(
            {
                "line": node.lineno,
                "target": target,
                "attribute": attribute,
                "default": default,
                "masks_absence": default in {"0", "None", "()", "[]", "''", '""', "False"},
            },
        )
    return rows


def model_field_names(module_name: str, class_name: str) -> tuple[str, ...]:
    try:
        module = __import__(module_name, fromlist=[class_name])
        model = getattr(module, class_name)
        return tuple(str(name) for name in model.model_fields)
    except Exception:  # noqa: BLE001 — code facts are best-effort, absence is reported as empty
        return ()


# ── table builders ───────────────────────────────────────────────────────────────


@dataclass(slots=True)
class Ctx:
    events: list[Event]
    lines: list[str]
    collected_at: str
    log_source: Source
    metrics: list[MetricSample]
    metrics_source: Source
    redis: dict[str, object]
    redis_source: Source
    pg: dict[str, object]
    pg_source: Source
    day: str
    container_label: str
    skipped_lines: int


def _metrics_named(ctx: Ctx, name: str) -> list[MetricSample]:
    return [sample for sample in ctx.metrics if sample.name == name]


def table_t1(ctx: Ctx) -> Table:
    cost_samples = _metrics_named(ctx, "palatium_llm_cost_usd_total")
    rows: list[dict[str, object]] = [
        {
            "level": "agent_role",
            "key": sample.labels.get("agent", "?"),
            "model": sample.labels.get("model", "?"),
            "primary": round(sample.value, 6),
            "unit": "USD",
            "window": "metrics: process lifetime (reset on restart)",
            "source": "metrics",
        }
        for sample in sorted(cost_samples, key=lambda s: -s.value)
    ]
    # P2: cost per concrete agent. ``agent`` is the role, which merges two context-enricher
    # agents and ``attachment_map`` into ``researcher``; ``agent_name`` is the only label
    # that can answer "what does this agent cost". Absent on pre-fix series, so the rows
    # simply do not appear there instead of pretending the role is the agent.
    rows.extend(
        {
            "level": "agent",
            "key": sample.labels["agent_name"],
            "model": sample.labels.get("model", "?"),
            "primary": round(sample.value, 6),
            "unit": "USD",
            "window": "metrics: process lifetime (reset on restart)",
            "source": "metrics",
        }
        for sample in sorted(
            [sample for sample in cost_samples if sample.labels.get("agent_name")],
            key=lambda s: -s.value,
        )
    )
    hashes = _as_dict(ctx.redis.get("hashes"))
    for key in sorted(hashes):
        for role, value in sorted(_as_dict(hashes[key]).items(), key=lambda item: -(_float(item[1]) or 0.0)):
            rows.append(
                {
                    "level": "agent_role" if not str(key).startswith("cost:user:") else "user_total",
                    "key": role,
                    "model": "n/a",
                    "primary": round(_float(value) or 0.0, 6),
                    "unit": "USD",
                    "window": f"redis day bucket: {key}",
                    "source": "redis",
                },
            )
    calls = Counter(_s(ev, "agent") for ev in _only(ctx.events, "harness.llm_call"))
    role_calls = Counter(_s(ev, "agent_role") for ev in _only(ctx.events, "harness.llm_call"))
    for agent, count in sorted(calls.items(), key=lambda item: -item[1]):
        if agent is None:
            continue
        rows.append(
            {
                "level": "agent",
                "key": agent,
                "model": "n/a",
                "primary": count,
                "unit": "llm_call attempts",
                "window": f"log container={ctx.container_label} (whole captured log)",
                "source": "log",
            },
        )
    # Cost per role *inside the captured log*: `cost_tracker.record` carries `cost_usd`
    # and the record's own window. This is the only cost number with a window that ends
    # when the log ends — the metrics/redis rows above describe a different window and
    # must never be added to it (A1: no sums between sources).
    role_cost: dict[str, float] = defaultdict(float)
    role_records: Counter[str] = Counter()
    for ev in _only(ctx.events, "cost_tracker.record"):
        role = _s(ev, "agent_role") or "?"
        value = _f(ev, "cost_usd")
        if value is None:
            continue
        role_cost[role] += value
        role_records[role] += 1
    for role, value in sorted(role_cost.items(), key=lambda item: -item[1]):
        rows.append(
            {
                "level": "agent_role",
                "key": role,
                "model": "n/a",
                "primary": round(value, 6),
                "unit": "USD",
                "window": f"log container={ctx.container_label} (whole captured log)",
                "source": "log",
            },
        )
    memory_keeper_usd: dict[str, object] = {}
    if "memory_keeper" in role_cost:
        memory_keeper_usd["log"] = round(role_cost["memory_keeper"], 6)
    metrics_cost = 0.0
    metrics_seen = False
    for sample in _metrics_named(ctx, "palatium_llm_cost_usd_total"):
        if sample.labels.get("agent") == "memory_keeper":
            metrics_seen = True
            metrics_cost += sample.value
    if metrics_seen:
        memory_keeper_usd["metrics"] = round(metrics_cost, 6)
    hashes = _as_dict(ctx.redis.get("hashes"))
    redis_buckets: dict[str, float] = {}
    for key in sorted(hashes):
        bucket = _as_dict(hashes[key])
        if "memory_keeper" in bucket and not str(key).startswith("cost:user:"):
            redis_buckets[str(key)] = round(_float(bucket["memory_keeper"]) or 0.0, 6)
    if len(redis_buckets) == 1:
        memory_keeper_usd["redis"] = next(iter(redis_buckets.values()))
    elif redis_buckets:
        memory_keeper_usd["redis"] = redis_buckets
    memory_keeper_facts = {
        "records": dict(sorted(role_records.items())),
        "memory_keeper_usd": memory_keeper_usd,
        "evidence_usd": 1.11,
    }
    table = Table(
        "t1",
        "T1. Cost and call volume by role and by agent",
        "metrics + redis + log",
        "LLM calls and USD per role (metrics/redis) and per agent name (log)",
        f"metrics=process lifetime; redis={ctx.day}; log=whole container log",
        ctx.collected_at,
        columns=("source", "level", "key", "model", "primary", "unit", "window"),
        rows=rows,
        data=memory_keeper_facts,
    )
    table.notes.append(
        "Cost per role has two windows here on purpose: the log row sums `cost_usd` from "
        "`cost_tracker.record` inside the captured log; the metrics/redis rows are their own "
        "process/day window. They are not comparable and are never added together.",
    )
    table.notes.append(
        f"`memory_keeper` evidence value ≈$1.11 (2026-11-21 window): this run sees "
        f"{memory_keeper_facts['memory_keeper_usd'] or 'no row'} per source. A value from another "
        "window cannot confirm the quoted figure — it only says the role is instrumented.",
    )
    if calls and role_calls:
        multi = [agent for agent, count in calls.items() if agent is not None and role_calls.get(agent, 0) == 0]
        table.notes.append(
            "Call volume by agent name comes from `harness.llm_call`; cost has no per-agent "
            "dimension: `Harness._record_cost` passes `config.role` "
            "(src/palatium_ai/application/agents/harness.py:380-386) and "
            "`palatium_llm_cost_usd_total` labels `agent` with that same role "
            "(src/palatium_ai/core/observability/metrics.py:108-112). A subagent whose role "
            "differs from its name is therefore unrecoverable from cost at all.",
        )
        if multi:
            table.notes.append(f"Agents missing a role-level call series: {', '.join(sorted(multi))}.")
    return table


def table_t2(ctx: Ctx) -> Table:
    """Reconcile the pre-send attempt counter with the post-success cost record, per trace.

    The join key is ``(trace_id, agent)`` against ``(trace_id, agent_role)``: the call site
    knows the agent name, the cost tracker knows only the role. A role shared by two agents
    inside one trace is therefore not separable — the row says so instead of inventing a split.
    """
    calls = _only(ctx.events, "harness.llm_call")
    records = _only(ctx.events, "cost_tracker.record")
    calls_by: Counter[tuple[str, str]] = Counter()
    records_by: Counter[tuple[str, str]] = Counter()
    roles_of: dict[str, Counter[str]] = defaultdict(Counter)
    agents_by_role: dict[tuple[str, str], set[str]] = defaultdict(set)
    failed: Counter[tuple[str, str]] = Counter()
    empty: Counter[tuple[str, str]] = Counter()
    for ev in calls:
        trace = _s(ev, "trace_id") or "no_trace"
        agent = _s(ev, "agent") or "?"
        role = _s(ev, "agent_role") or "?"
        calls_by[(trace, agent)] += 1
        roles_of[agent][role] += 1
        agents_by_role[(trace, role)].add(agent)
    for ev in records:
        records_by[(_s(ev, "trace_id") or "no_trace", _s(ev, "agent_role") or "?")] += 1
    for ev in _only(ctx.events, "llm.attempt_failed"):
        failed[(_s(ev, "trace_id") or "no_trace", _s(ev, "agent") or "?")] += 1
    for ev in _only(ctx.events, "llm.empty_response"):
        empty[(_s(ev, "trace_id") or "no_trace", _s(ev, "agent") or "?")] += 1

    rows: list[dict[str, object]] = []
    for (trace, agent), attempts in sorted(calls_by.items(), key=lambda item: (-item[1], item[0])):
        roles = list(roles_of[agent])
        shared = any(len(agents_by_role[(trace, role)]) > 1 for role in roles)
        recorded = None if shared else sum(records_by[(trace, role)] for role in roles)
        rows.append(
            {
                "trace_id": trace,
                "agent": agent,
                "agent_role": ", ".join(sorted(roles)),
                "llm_call": attempts,
                "cost_record": "shared_role" if shared else (recorded or 0),
                "delta": "shared_role" if shared else attempts - (recorded or 0),
                "attempt_failed": failed.get((trace, agent), 0),
                "empty_response": empty.get((trace, agent), 0),
            },
        )
    table = Table(
        "t2",
        "T2. Counter reconciliation: pre-send attempt vs post-success cost record",
        "log",
        "harness.llm_call / cost_tracker.record / llm.attempt_failed / llm.empty_response, joined by (trace_id, agent|role)",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("trace_id", "agent", "agent_role", "llm_call", "cost_record", "delta", "attempt_failed", "empty_response"),
        rows=rows,
    )
    table.notes.append(
        "`harness.llm_call` fires before the request (attempt), `cost_tracker.record` after a "
        "billed completion, so `delta` counts attempts that produced no billable completion. "
        "`cost_tracker.record` is logged at DEBUG (src/palatium_ai/core/observability/cost_tracker.py:60); "
        "zero rows for an agent with non-zero `llm_call` means the log level, not necessarily a defect.",
    )
    total_calls = sum(calls_by.values())
    total_records = sum(records_by.values())
    missing = sum(int(row["delta"]) for row in rows if isinstance(row["delta"], int))
    attachment_map_calls = sum(1 for ev in calls if (_s(ev, "agent") or "").startswith("attachment_map"))
    hypothesis_matches = missing > 0 and missing == attachment_map_calls
    table.data = {
        "llm_call": total_calls,
        "cost_record": total_records,
        "missing": missing,
        "attempt_failed": len(_only(ctx.events, "llm.attempt_failed")),
        "attachment_map_calls": attachment_map_calls,
        "hypothesis_matches": hypothesis_matches,
    }
    table.notes.append(
        f"Totals: llm_call={total_calls}, cost_tracker.record={total_records}, "
        f"unmatched attempts across non-shared rows={missing}, attachment_map calls={attachment_map_calls}. "
        f"Hypothesis 'the missing records are attachment_map' → {'supported' if hypothesis_matches else 'not supported'}.",
    )
    if total_records and not missing:
        table.notes.append(
            "Every attempt in this window produced a cost record: the previously reported three "
            "missing records are not reproducible here.",
        )
    if not total_records and ctx.redis_source.available:
        table.notes.append(
            "Redis carries cost buckets while the log has no `cost_tracker.record` line: the record path is invisible at INFO."
        )
    return table


def table_t3(ctx: Ctx) -> Table:
    fields = {
        "agent_role": "agent_role",
        "model": "model",
        "response_format": "response_format",
        "prompt_version": "prompt_version",
        "max_retries": "max_retries",
        # C5: the request-time line can only report what was *requested*; the applied value
        # lives in ``llm.params.negotiated``. Reading the applied name here would silently
        # render "n/a" for every call after the rename.
        "requested_effort": "requested_reasoning_effort",
        "requested_verbosity": "requested_verbosity",
    }
    per_agent: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    calls: Counter[str] = Counter()
    for ev in _only(ctx.events, "harness.llm_call"):
        agent = _s(ev, "agent")
        if agent is None:
            continue
        calls[agent] += 1
        for column, key in fields.items():
            value = _get(ev, key)
            per_agent[agent][column][str(value)] += 1
    rows: list[dict[str, object]] = []
    for agent in sorted(calls):
        row: dict[str, object] = {"agent": agent, "calls": calls[agent]}
        for column in fields:
            counts = per_agent[agent][column]
            rendered = ", ".join(f"{value}×{count}" for value, count in counts.most_common(4))
            row[column] = rendered or "n/a"
            row[f"{column}_distinct"] = len(counts)
        rows.append(row)
    return Table(
        "t3",
        "T3. Per-agent call parameters (model tier, effort, format, retries, prompt version)",
        "log",
        "distinct values seen per agent across harness.llm_call",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=(
            "agent",
            "calls",
            "agent_role",
            "model",
            "response_format",
            "prompt_version",
            "max_retries",
            "requested_effort",
            "requested_verbosity",
            "model_distinct",
            "response_format_distinct",
            "prompt_version_distinct",
            "requested_effort_distinct",
            "requested_verbosity_distinct",
        ),
        rows=rows,
        notes=[
            "A `_distinct` value > 1 means the same agent was called with different parameters inside one window.",
            "`requested_*` is what the policy asked for; a dropped axis is not visible here — "
            "`llm.params.negotiated` carries `requested_params`/`applied_params` (C5).",
        ],
    )


def table_t4(ctx: Ctx) -> Table:
    trace_tasks: dict[str, set[str]] = defaultdict(set)
    trace_events: Counter[str] = Counter()
    for ev in ctx.events:
        trace = _s(ev, "trace_id")
        if trace is None:
            continue
        trace_events[trace] += 1
        task = _turn(ev)
        if task is not None:
            trace_tasks[trace].add(task)
    multi = [(trace, tasks) for trace, tasks in trace_tasks.items() if len(tasks) > 1]
    rows: list[dict[str, object]] = []
    for trace, tasks in sorted(multi, key=lambda item: -len(item[1])):
        rows.append(
            {"trace_id": trace, "task_ids": len(tasks), "examples": ", ".join(sorted(tasks)[:4]), "events": trace_events[trace]}
        )
    table = Table(
        "t4",
        "T4. One trace_id → how many turn ids",
        "log",
        "grouped by trace_id (contextvar), turn_id as turn identity (== checkpoint task_id)",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("trace_id", "task_ids", "examples", "events"),
        rows=rows,
    )
    table.notes.append(
        f"traces carrying a turn_id: {len(trace_tasks)}; traces with >1 turn_id: {len(multi)}. "
        "A reused contextvar in a websocket session produces exactly this shape. "
        "`trace_id` must not be used as a turn key until the count is 0 (I14).",
    )
    return table


def table_t5(ctx: Ctx) -> Table:
    attempts: Counter[tuple[str, str]] = Counter()
    max_attempt: dict[tuple[str, str], int] = {}
    retries_seen: Counter[str] = Counter()
    for ev in _only(ctx.events, "harness.llm_call"):
        agent = _s(ev, "agent") or "?"
        # `harness.llm_call` logs no task_id; the trace is the widest identity it carries.
        task = _turn(ev) or _s(ev, "trace_id") or "?"
        attempt = _n(ev, "attempt") or 0
        attempts[(agent, task)] += 1
        max_attempt[(agent, task)] = max(max_attempt.get((agent, task), 0), attempt)
        if attempt > 1:
            retries_seen[agent] += 1
    duplicated = [
        (agent, task, count) for (agent, task), count in attempts.items() if count > 1 and max_attempt[(agent, task)] == 1
    ]
    rows: list[dict[str, object]] = [
        {
            "agent": agent,
            "turn": task,
            "calls": count,
            "max_attempt": max_attempt[(agent, task)],
        }
        for (agent, task), count in sorted(attempts.items(), key=lambda item: -item[1])
        if max_attempt[(agent, task)] > 1
    ]
    failed = len(_only(ctx.events, "llm.attempt_failed"))
    empty = len(_only(ctx.events, "llm.empty_response"))
    table = Table(
        "t5",
        "T5. Retries: attempt > 1 and whether `llm.attempt_failed` is wired",
        "log",
        "attempt counter per (agent, task_id or trace_id) plus failure/empty events",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("agent", "turn", "calls", "max_attempt"),
        rows=rows,
    )
    table.notes.append(
        f"llm.attempt_failed={failed}, llm.empty_response={empty}, agents retried={dict(retries_seen) or 'none'}.",
    )
    if duplicated:
        table.notes.append(
            "calls repeated with attempt=1 within one trace (a second request, not a retry): "
            + ", ".join(f"{agent}×{count} on {task}" for agent, task, count in duplicated[:6]),
        )
    else:
        table.notes.append("no agent was called twice on one task without an incrementing attempt.")
    orphan = sorted({agent for agent, task in attempts if task == "?"})
    if orphan:
        table.notes.append(
            "agents whose calls carry neither turn_id nor trace_id: "
            + ", ".join(orphan)
            + " — unattributable to a turn (see T2 'no_trace' rows), a correlation gap, not a retry.",
        )
    table.notes.append(
        "Emission sites exist in both branches: retry hook and terminal failure "
        "(src/palatium_ai/application/agents/harness.py:536-548 and 571-584). "
        "A zero here therefore means no failed attempt in the window — or a log level above WARNING, "
        "which the same check must rule out via `/metrics` `palatium_agent_errors_total`.",
    )
    return table


def table_t6(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = []
    if ctx.pg_source.available:
        facts = _as_dict(ctx.pg.get("scratchpad"))
        for name, value in sorted(facts.items()):
            rows.append({"metric": name, "value": value, "source": "postgres memory.entries", "note": ""})
        rows_total = _int(facts.get("rows")) or 0
        rows.append(
            {
                "metric": "entries_per_scratchpad_row",
                "value": (float(_int(facts.get("slots_total")) or 0) / rows_total) if rows_total else "n/a",
                "source": "postgres memory.entries",
                "note": "average slots per stored pad",
            },
        )
    code_rows: list[dict[str, object]] = [
        {
            "metric": "pin_score_formula",
            "value": "score = 10000 - idx",
            "source": "src/palatium_ai/domain/memory/scratchpad.py:40-52",
            "note": "as_memory_hits pins newest-first by a large constant offset",
        },
        {
            "metric": "window_cap",
            "value": "max_slots = 8, order = order[-8:]",
            "source": "src/palatium_ai/domain/policies/scratchpad.py:18,51-53",
            "note": "a pad over 8 slots is truncated to the newest 8",
        },
        {
            "metric": "storage_key",
            "value": "namespace=thread_namespace(thread_id), key=session_scratchpad",
            "source": "src/palatium_ai/application/services/session_scratchpad.py:23,69-72",
            "note": "one blob per thread, slots_json as a JSON string inside the dict",
        },
        {
            "metric": "per_fact_entry_key",
            "value": "none — slots have no entry_key/subject of their own",
            "source": "src/palatium_ai/application/services/session_scratchpad.py:69-72",
            "note": "a fact can only be found through the whole pad, not by key",
        },
    ]
    rows.extend(code_rows)
    table = Table(
        "t6",
        "T6. Scratchpad: pin score, window, storage shape",
        "postgres + code",
        "memory.entries rows with entry_key=session_scratchpad plus the owning code paths",
        f"whole database snapshot at {ctx.collected_at}",
        ctx.collected_at,
        columns=("metric", "value", "source", "note"),
        rows=rows,
    )
    if ctx.pg_source.available:
        scratchpad = _as_dict(ctx.pg.get("scratchpad"))
        rows_total = _int(scratchpad.get("rows")) or 0
        slots_max = _int(scratchpad.get("slots_max")) or 0
        table.notes.append(f"pads stored={rows_total}, max slots in one pad={slots_max} (window cap 8).")
        if slots_max > 8:
            table.notes.append(
                "A pad stored more than 8 slots: the cap is applied on read, not on write — the blob keeps the overflow."
            )
    else:
        table.status = "partial"
        table.detail = f"postgres unavailable, only code facts below: {ctx.pg_source.detail}"
        table.notes.append(f"postgres unavailable: {ctx.pg_source.detail}")
    return table


def table_t7(ctx: Ctx) -> Table:
    if not ctx.pg_source.available:
        return _unavailable(
            "t7",
            "T7. WorkerResult: checkpoint vs log projection",
            "postgres + log",
            "execution.worker_result per turn against agent.worker.execution",
            detail=ctx.pg_source.detail,
            collected_at=ctx.collected_at,
        )
    checkpoints = _as_list(ctx.pg.get("checkpoints_scanned"))
    latest: dict[str, dict[str, object]] = {}
    for item in checkpoints:
        if not isinstance(item, dict):
            continue
        execution = item.get("execution")
        if not isinstance(execution, dict):
            continue
        task_id = str(execution.get("task_id") or item.get("task_id") or "")
        if not task_id or task_id in latest:
            continue
        latest[task_id] = {"execution": execution, "thread_id": item.get("thread_id"), "ts": item.get("ts")}
    reasoning: dict[str, Event] = {}
    for ev in _only(ctx.events, "agent.turn.reasoning"):
        task = _turn(ev)
        if task is not None and task not in reasoning:
            reasoning[task] = ev
    worker_events = _only(ctx.events, "agent.worker.execution")
    measured_in_log = [ev for ev in worker_events if _s(ev, "evidence_status") is not None]
    findings_sources = Counter(_s(ev, "findings_source") or "n/a" for ev in worker_events)

    rows: list[dict[str, object]] = []
    groups: Counter[tuple[str, str]] = Counter()
    examples: dict[tuple[str, str], list[str]] = defaultdict(list)
    for task_id, payload in sorted(latest.items(), key=lambda item: str(item[1].get("ts") or ""), reverse=True):
        execution = payload["execution"]
        assert isinstance(execution, dict)  # noqa: S101 — narrowed by the builder above
        verdict = "present" if execution.get("has_worker_result") else "None"
        status = str(execution.get("status") or "n/a")
        groups[(status, verdict)] += 1
        if len(examples[(status, verdict)]) < 3:
            examples[(status, verdict)].append(task_id)
        event = reasoning.get(task_id)
        if event is None:
            continue
        rows.append(
            {
                "task_id": task_id,
                "checkpoint_status": status,
                "checkpoint_worker_result": verdict,
                "checkpoint_findings": execution.get("findings"),
                "log_worker_status": _s(event, "worker_status"),
                "log_worker_findings_count": _n(event, "worker_findings_count"),
                "log_evidence_status": "absent (event carries no measured record)",
                "join": "exact: agent.turn.reasoning.turn_id == checkpoint task_id",
            },
        )
    for (status, verdict), count in sorted(groups.items(), key=lambda item: -item[1]):
        rows.append(
            {
                "task_id": f"<all {count} turns with status={status}>",
                "checkpoint_status": status,
                "checkpoint_worker_result": verdict,
                "checkpoint_findings": "—",
                "log_worker_status": "—",
                "log_worker_findings_count": "—",
                "log_evidence_status": "—",
                "join": f"summary, examples: {', '.join(examples[(status, verdict)])}",
            },
        )
    table = Table(
        "t7",
        "T7. WorkerResult in the checkpoint vs the log projection",
        "postgres checkpoints + log",
        (
            f"latest {len(checkpoints)} checkpoints decoded (newest first); detailed rows join "
            "agent.turn.reasoning by turn_id (== checkpoint task_id), summary rows are the whole set"
        ),
        "Postgres snapshot + whole container log",
        ctx.collected_at,
        columns=(
            "task_id",
            "checkpoint_status",
            "checkpoint_worker_result",
            "checkpoint_findings",
            "log_worker_status",
            "log_worker_findings_count",
            "log_evidence_status",
            "join",
        ),
        rows=rows,
    )
    executions: list[dict[str, object]] = []
    for payload in latest.values():
        execution = payload.get("execution")
        if isinstance(execution, dict):
            executions.append(execution)
    success = [execution for execution in executions if execution.get("status") == "success"]
    unmeasured = [execution for execution in success if not execution.get("has_worker_result")]
    measured = [execution for execution in executions if execution.get("has_worker_result")]
    table.notes.append(
        f"turns={len(latest)}, success={len(success)}, success with worker_result=None={len(unmeasured)} "
        f"({_pct(len(unmeasured), len(success))} of successes), measured turns={len(measured)}.",
    )
    table.notes.append(
        f"agent.worker.execution events in the log window: {len(worker_events)}, carrying `evidence_status` "
        f"(i.e. actually measured): {len(measured_in_log)}; findings_source values: {dict(findings_sources)}. "
        "Both `agent.worker.execution` and `agent.turn.reasoning` carry `turn_id`, which equals the "
        "checkpoint's `execution.task_id` (bind_turn_log_context) — so the join is exact, and every joined "
        "row above shows the projection saying `success` over an unmeasured checkpoint. "
        "`agent.turn.reasoning` prints `worker_findings_count` from `result.worker_findings` (0) while the "
        "checkpoint holds `worker_result=None`.",
    )
    table.notes.append(
        "`worker_result=None` is the honest 'not measured' state of SPEC-001 §5 — it is not zero "
        "findings. `agent.worker.execution` already distinguishes them via the presence of "
        "`evidence_status` (src/palatium_ai/application/orchestration/nodes.py:969-995); the "
        "reasoning event does not.",
    )
    table.data = {
        "turns": len(latest),
        "success_turns": len(success),
        "success_unmeasured": len(unmeasured),
        "measured_turns": len(measured),
        "worker_events": len(worker_events),
        "worker_events_measured": len(measured_in_log),
    }
    return table


def table_t8(ctx: Ctx) -> Table:
    path = REPO_ROOT / "src/palatium_ai/application/services/turn_reasoning_audit.py"
    if not path.exists():
        return _unavailable(
            "t8",
            "T8. turn_reasoning_audit getattr inventory",
            "code",
            str(path),
            detail="file missing",
            collected_at=ctx.collected_at,
        )
    worker_fields = model_field_names("palatium_ai.domain.agents.evidence", "WorkerResult")
    execution_fields = model_field_names("palatium_ai.domain.agents.researcher", "ResearcherTaskResult")
    rows: list[dict[str, object]] = []
    for item in getattr_inventory(path):
        attribute = str(item["attribute"])
        rows.append(
            {
                "line": item["line"],
                "target": item["target"],
                "attribute": attribute,
                "default": item["default"],
                "masks_absence": "yes" if item["masks_absence"] else "no",
                "on_WorkerResult": "yes" if attribute in worker_fields else "no",
                "on_ResearcherTaskResult": "yes" if attribute in execution_fields else "no",
            },
        )
    table = Table(
        "t8",
        "T8. `turn_reasoning_audit` projections: which getattr masks absence",
        "code",
        f"ast inventory of {path.relative_to(REPO_ROOT)}",
        "repository at HEAD (read-only)",
        ctx.collected_at,
        columns=("line", "target", "attribute", "default", "masks_absence", "on_WorkerResult", "on_ResearcherTaskResult"),
        rows=rows,
    )
    table.notes.append(f"WorkerResult fields: {', '.join(worker_fields) or 'n/a'}.")
    table.notes.append(
        "`worker_status` reads `execution.status` — the transport status of AgentOutput — while the "
        "measured verdict lives in `execution.worker_result.status`. `worker_findings_count` reads the "
        "analyst branch's quote list, which is empty on the researcher path by construction. Both are "
        "`masks_absence=yes` when the execution is None (0/None instead of 'unmeasured').",
    )
    return table


def table_t9(ctx: Ctx) -> Table:
    pairs: Counter[tuple[str, str]] = Counter()
    examples: dict[tuple[str, str], list[str]] = defaultdict(list)
    for ev in _only(ctx.events, "agent.turn.reasoning"):
        intent = _s(ev, "intent_task_kind") or "n/a"
        routed = _s(ev, "task_kind") or "n/a"
        pairs[(intent, routed)] += 1
        task = _turn(ev)
        if task is not None and len(examples[(intent, routed)]) < 3:
            examples[(intent, routed)].append(task)
    rows = [
        {
            "intent_task_kind": intent,
            "task_kind": routed,
            "turns": count,
            "example_task_ids": ", ".join(examples[(intent, routed)]),
        }
        for (intent, routed), count in sorted(pairs.items(), key=lambda item: -item[1])
    ]
    table = Table(
        "t9",
        "T9. `task_kind` vs `intent_task_kind`",
        "log",
        "one row per observed (intent, routed) pair on agent.turn.reasoning",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("intent_task_kind", "task_kind", "turns", "example_task_ids"),
        rows=rows,
    )
    mismatched = sum(
        count for (intent, routed), count in pairs.items() if intent != routed and intent != "n/a" and routed != "n/a"
    )
    table.notes.append(f"turns where the routed kind differs from the intent kind: {mismatched}.")
    table.notes.append(
        "Consumers: `task_kind` drives `policy.turn_policy` and `route_after_intent` "
        "(src/palatium_ai/application/orchestration/nodes.py:744-764); `intent_task_kind` is log-only. "
        "A mismatch is a routing question, not a logging one.",
    )
    return table


def table_t10(ctx: Ctx) -> Table:
    groups: Counter[tuple[str, str, str]] = Counter()
    examples: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for ev in ctx.events:
        if ev.name not in {"agent.turn.reasoning", "agent.turn.start", "agent.turn.hops"}:
            continue
        kind = _s(ev, "task_kind") or _s(ev, "selected_strategy") or "n/a"
        choice = _bool(_get(ev, "requires_user_choice"))
        rendered = "n/a" if choice is None else str(choice).lower()
        key = (kind, rendered, _s(ev, "selected_strategy") or "n/a")
        groups[key] += 1
        task = _turn(ev)
        if task is not None and len(examples[key]) < 3:
            examples[key].append(task)
    rows = [
        {
            "task_kind": key[0],
            "requires_user_choice": key[1],
            "selected_strategy": key[2],
            "turns": count,
            "example_task_ids": ", ".join(examples[key]),
        }
        for key, count in sorted(groups.items(), key=lambda item: -item[1])
    ]
    table = Table(
        "t10",
        "T10. `requires_user_choice` on clarification turns",
        "log",
        "routing flags per (task_kind, strategy) from turn events",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("task_kind", "requires_user_choice", "selected_strategy", "turns", "example_task_ids"),
        rows=rows,
    )
    ask_without_choice = sum(
        count for (kind, choice, _strategy), count in groups.items() if kind == "clarification_needed" and choice == "false"
    )
    table.notes.append(
        f"clarification_needed turns with requires_user_choice=false: {ask_without_choice}. "
        "Owner of the flag is `RoutingIntent` (src/palatium_ai/application/services/turn_reasoning_audit.py:92-105); "
        "the log records it, so a False on an asking turn is a router value, not a log default.",
    )
    return table


def table_t11(ctx: Ctx) -> Table:
    calls = [ev for ev in _only(ctx.events, "harness.llm_call") if (_s(ev, "agent") or "").startswith("attachment_map")]
    rows: list[dict[str, object]] = []
    previous: Event | None = None
    for ev in calls:
        gap = _ms_between(ev.ts, previous.ts) if previous is not None else None
        same_task = previous is not None and _turn(previous) == _turn(ev)
        rows.append(
            {
                "ts": ev.ts.isoformat() if ev.ts else "n/a",
                "task_id": _turn(ev) or "n/a",
                "trace_id": _s(ev, "trace_id") or "n/a",
                "model": _s(ev, "model") or "n/a",
                "agent_role": _s(ev, "agent_role") or "n/a",
                "response_format": _s(ev, "response_format") or "n/a",
                "prompt_version": _s(ev, "prompt_version") or "n/a",
                "attempt": _n(ev, "attempt") or 0,
                "gap_to_previous_ms": gap if same_task else "other_task",
            },
        )
        previous = ev
    table = Table(
        "t11",
        "T11. attachment_map subagent calls",
        "log",
        "harness.llm_call rows whose agent starts with attachment_map",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=(
            "ts",
            "task_id",
            "trace_id",
            "model",
            "agent_role",
            "response_format",
            "prompt_version",
            "attempt",
            "gap_to_previous_ms",
        ),
        rows=rows,
    )
    close = [row for row in rows if isinstance(row["gap_to_previous_ms"], int) and row["gap_to_previous_ms"] <= 50]
    table.notes.append(
        f"calls={len(rows)}, same-task pairs within 50 ms={len(close)}. Metrics cannot isolate the "
        "subagent: it is configured with role=researcher "
        "(src/palatium_ai/application/wiring.py:275-305), so its USD lands in the researcher role.",
    )
    if rows:
        roles = sorted({str(row["agent_role"]) for row in rows})
        table.notes.append(f"agent_role values on these calls: {', '.join(roles)}.")
    else:
        table.status = "no_data"
        table.detail = (
            "no attachment_map call in this log window: the quoted 10:28:34.742/.765 double call "
            "cannot be reproduced here and must be re-checked against the artifact that captured it."
        )
    return table


def encoding_facts(events: list[Event]) -> tuple[dict[str, int], list[dict[str, object]]]:
    """Count strings whose bytes read back as mojibake: a capture defect, not a model defect."""
    counts: Counter[str] = Counter()
    samples: list[dict[str, object]] = []
    for ev in events:
        for key, value in ev.fields.items():
            if not isinstance(value, str):
                continue
            if not any(marker in value for marker in _MOJIBAKE):
                continue
            label = f"{ev.name}.{key}"
            counts[label] += 1
            if len(samples) < 20:
                samples.append({"field": label, "hex": value.encode("utf-8")[:40].hex(), "chars": len(value)})
    return dict(counts), samples


def table_t12(ctx: Ctx) -> Table:
    formatter_calls = [ev for ev in ctx.events if (_s(ev, "agent_role") or "") == "formatter" and ev.name == "harness.llm_call"]
    by_task: dict[str, list[Event]] = defaultdict(list)
    for ev in formatter_calls:
        by_task[_turn(ev) or "?"].append(ev)
    rows: list[dict[str, object]] = []
    for task_id, events in sorted(by_task.items()):
        ordered = sorted(events, key=lambda ev: (ev.ts or datetime.min.replace(tzinfo=UTC), ev.name))
        for index, ev in enumerate(ordered):
            previous = ordered[index - 1] if index else None
            rows.append(
                {
                    "task_id": task_id,
                    "step": index + 1,
                    "path": "stream" if _bool(_get(ev, "stream")) else "generate",
                    "response_format": _s(ev, "response_format") or "n/a",
                    "prompt_version": _s(ev, "prompt_version") or "n/a",
                    "gap_ms": _ms_between(ev.ts, previous.ts) if previous is not None else None,
                },
            )
    switches = [row for row in rows if row["path"] == "generate" and isinstance(row["gap_ms"], int) and row["gap_ms"] >= 0]
    table = Table(
        "t12",
        "T12. Formatter path: stream(json_schema) → generate(text)",
        "log + code",
        "formatter calls per task in timestamp order",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("task_id", "step", "path", "response_format", "prompt_version", "gap_ms"),
        rows=rows,
    )
    table.notes.append(
        f"formatter tasks={len(by_task)}, calls={len(rows)}, generate-after-stream transitions={len(switches)}. "
        "The switch lives in src/palatium_ai/application/agents/formatter/llm_stream.py:127-146; "
        "the pair is by design, but a `generate` call with `response_format=text` after a "
        "`json_schema` stream means the schema was dropped for the second half.",
    )
    mojibake, _samples = encoding_facts(ctx.events)
    total_mojibake = sum(mojibake.values())
    table.notes.append(
        f"double-encoded strings in the captured log: {total_mojibake}"
        + (f" ({', '.join(f'{field}×{count}' for field, count in sorted(mojibake.items())[:5])})" if total_mojibake else "")
        + ". A non-zero count is an artifact of the log capture or of the file encoding, not of the model: "
        "compare the same field's bytes before reading any string comparison as a content difference.",
    )
    return table


def table_t13(ctx: Ctx) -> Table:
    corrupted: Counter[str] = Counter()
    nested_gap = 0
    nested_clean_top = 0
    samples: list[dict[str, object]] = []
    for ev in ctx.events:
        for key, value in ev.fields.items():
            if not isinstance(value, str):
                continue
            if _REDACTION_TOKEN.search(value):
                corrupted[key] += 1
                if len(samples) < 20 and not any(item["field"] == key for item in samples):
                    samples.append({"field": key, "event": ev.name, "hex": value.encode("utf-8")[:40].hex()})
        payload = ev.fields.get("payload")
        if isinstance(payload, dict):
            for key, value in payload.items():
                if not isinstance(value, str) or not _REDACTION_TOKEN.search(value):
                    continue
                corrupted[f"payload.{key}"] += 1
                top = ev.fields.get(key)
                if top is None:
                    nested_gap += 1
                elif isinstance(top, str) and not _REDACTION_TOKEN.search(top):
                    nested_clean_top += 1
    raw_lines_with_token = sum(1 for line in ctx.lines if _REDACTION_TOKEN.search(line))
    rows = [
        {"field": name, "occurrences": count, "source": "event field"}
        for name, count in sorted(corrupted.items(), key=lambda item: -item[1])
    ]
    if not rows:
        rows = [{"field": "none", "occurrences": 0, "source": "event field"}]
    table = Table(
        "t13",
        "T13. Identifier redaction: does `<phone>` land on an id",
        "log + code",
        "redaction tokens in field values, split by top-level vs nested payload",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("field", "occurrences", "source"),
        rows=rows,
    )
    table.notes.append(
        f"lines containing a redaction token={raw_lines_with_token}, corrupted id-shaped field values={sum(corrupted.values())}, "
        f"nested-only occurrences={nested_gap}, nested-corrupt-while-top-clean={nested_clean_top}.",
    )
    if nested_clean_top:
        table.notes.append(
            "The same field is clean at the top level and redacted inside `payload`: the processors "
            "cover the event keys but not values nested one level down — that is the gap to reproduce."
        )
    table.notes.append(
        "Guards exist in code: `identifier_spans` keeps UUIDs and 32-hex ids out of the phone matcher "
        "(src/palatium_ai/core/security/pii/detectors.py:50-73) and `redact_observability_strings` "
        "preserves `_IDENTIFIER_FIELDS` (src/palatium_ai/core/logging/processors.py:58-84). "
        "Whether the field is covered depends on the processor chain, which is what this count measures.",
    )
    if samples:
        table.notes.append(
            "First corrupted field bytes are in the JSON artifact (gitignored) — kept out of the tracked "
            "report because a redacted value may still be adjacent to user text.",
        )
    return table


# ── A1 tables added 2026-11-22 (rewrite, resolve, admission, coverage, stop reason,
#    embeddings, text format) ────────────────────────────────────────────────────


def _file_bucket(count: int | None) -> str:
    """Thread size bucket: the card's usefulness changes at 0/1/2/many."""
    if count is None:
        return "unknown"
    if count <= 0:
        return "0"
    if count == 1:
        return "1"
    if count == 2:
        return "2"
    return "3+"


def table_t14(ctx: Ctx) -> Table:
    """A1(e): raw ask → rewritten ask diff, and how often the rewrite balloons.

    D2 instrument: ``contextualizer.rewrite_applied`` is logged on **every** rewrite with
    a structural diff (counts only: raw/rewritten/added chars, content added/dropped,
    requirement units lost, ballooned). Old captures only carry the dropped-ask warning;
    it is used as a fallback so the table still renders there, but its share is a lower
    bound (successful rewrites are invisible) and is reported as ``partial``.
    """
    from palatium_ai.domain.policies.rewrite_coverage import rewrite_ballooned

    applied: list[Event] = _only(ctx.events, "contextualizer.rewrite_applied")
    dropped: list[Event] = _only(ctx.events, "contextualizer.rewrite_dropped_user_ask")
    events = applied or dropped
    rows: list[dict[str, object]] = []
    flagged = 0
    ballooned_rows = 0
    for ev in events:
        raw = _n(ev, "raw_chars")
        rewritten = _n(ev, "rewritten_chars")
        if raw is None or rewritten is None or raw <= 0:
            continue
        inflated = _b(ev, "ballooned")
        ballooned = inflated if inflated is not None else rewrite_ballooned(raw, rewritten)
        is_flagged = _b(ev, "requirement_dropped")
        if is_flagged is None:
            is_flagged = ev.name == "contextualizer.rewrite_dropped_user_ask"
        flagged += int(is_flagged)
        ballooned_rows += int(ballooned)
        rows.append(
            {
                "task_id": _turn(ev) or "?",
                "raw_chars": raw,
                "rewritten_chars": rewritten,
                "growth": round(rewritten / raw, 2),
                "ballooned": int(ballooned),
                "event": ev.name,
            },
        )
    rewrite_calls = sum(
        1
        for ev in _only(ctx.events, "harness.llm_call")
        if (_s(ev, "agent_role") or _s(ev, "agent") or "").startswith("context_enricher")
    )
    observed = len(rows)
    table = Table(
        "t14",
        "T14. Contextualizer rewrite: raw chars → rewritten chars",
        "log",
        "contextualizer.rewrite_applied diff (fallback: rewrite_dropped_user_ask) + harness.llm_call(context_enricher)",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("task_id", "raw_chars", "rewritten_chars", "growth", "ballooned", "event"),
        rows=rows,
        data={
            "flagged": flagged,
            "ballooned": ballooned_rows,
            "rewrites_observed": observed,
            "rewrite_calls": rewrite_calls,
            "flagged_share_of_calls": (flagged / rewrite_calls) if rewrite_calls and flagged <= rewrite_calls else None,
            "ballooned_share_of_rewrites": (ballooned_rows / observed) if observed else None,
        },
    )
    if not observed:
        table.status = "partial"
        table.detail = (
            "no length pair in this window: neither contextualizer.rewrite_applied nor the "
            "dropped-ask warning carries raw/rewritten chars, so the ballooning share "
            "cannot be computed (successful rewrites are invisible)."
        )
    elif not applied:
        table.status = "partial"
        table.detail = (
            "pre-D2 capture: only the dropped-ask warning carries lengths, so `flagged` and "
            "`ballooned` are lower bounds, not rates over all rewrites."
        )
    table.notes.append(
        "A1(e): the detector is `rewrite_ballooned` "
        "(src/palatium_ai/domain/policies/rewrite_coverage.py), threshold max(2×raw, 48 chars), "
        "imported here so the audit cannot drift from the policy.",
    )
    return table


def table_t15(ctx: Ctx) -> Table:
    """A1(f): resolve reason × status × ranking × thread size, one row per event."""
    resolve_events = _only(ctx.events, "attachment_reference.resolve")
    if not resolve_events:
        return Table(
            "t15",
            "T15. Attachment resolve: reason × status × score × thread size",
            "log",
            "attachment_reference.resolve rows",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail=(
                "0 attachment_reference.resolve rows: the resolver event is absent from this window. "
                "That is not a measurement of zero resolutions (I7)."
            ),
            columns=("status", "reason", "file_bucket", "policy_version", "score_top", "score_margin", "candidates"),
        )
    rows: list[dict[str, object]] = []
    decisive_ambiguous = 0
    for ev in resolve_events:
        status = _s(ev, "status") or "?"
        score_top = _f(ev, "score_top")
        margin = _f(ev, "score_margin")
        if status == "ambiguous" and score_top is not None and margin is not None and score_top >= 0.999 and margin >= 0.5:
            decisive_ambiguous += 1
        rows.append(
            {
                "status": status,
                "reason": _s(ev, "reason") or "?",
                "file_bucket": _file_bucket(_n(ev, "thread_file_count")),
                "policy_version": _s(ev, "policy_version") or "n/a",
                "score_top": score_top,
                "score_margin": margin,
                "candidates": _n(ev, "candidate_count"),
            },
        )
    table = Table(
        "t15",
        "T15. Attachment resolve: reason × status × score × thread size",
        "log",
        "attachment_reference.resolve rows, one per event",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("status", "reason", "file_bucket", "policy_version", "score_top", "score_margin", "candidates"),
        rows=rows,
        data={"ambiguous_decisive_scores": decisive_ambiguous},
    )
    table.notes.append(
        f"ambiguous rows with score_top≥0.999 and score_margin≥0.5: {decisive_ambiguous}. A high top score "
        "plus a wide margin that still ends `ambiguous` means an early structural exit overrides scoring "
        "(E1): the ranking is not the deciding rule there.",
    )
    table.notes.append(
        "`thread_file_count` is bucketed, not printed raw: 0/1/2/3+ is the decision boundary for a card; "
        "the exact count stays in the raw JSON artifact.",
    )
    return table


def table_t16(ctx: Ctx) -> Table:
    """A1(g): admission table — why a stated fact was not extracted, by turn kind."""
    rows_counter: Counter[tuple[str, str, str]] = Counter()
    admitted = 0
    for ev in ctx.events:
        if ev.name == "memory_extract.skipped":
            rows_counter[("skipped", _s(ev, "reason") or "?", _s(ev, "task_kind") or "?")] += 1
        elif ev.name in {"memory_extract.profile_capture", "memory_extract.profile_slot_answer"}:
            admitted += 1
            rows_counter[("admitted", ev.name.rsplit(".", 1)[-1], _s(ev, "task_kind") or "?")] += 1
        elif ev.name == "memory_extract.admitted":
            # Plain admits are the majority and used to be silent; without them the table
            # printed "no_data" for a window where admission ran on every turn.
            admitted += 1
            rows_counter[("admitted", _s(ev, "reason") or "?", _s(ev, "task_kind") or "?")] += 1
    if not rows_counter:
        return Table(
            "t16",
            "T16. Memory admission: reason × task_kind",
            "log",
            "memory_extract.skipped / admitted / profile_capture / profile_slot_answer rows",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail=(
                "0 admission events in this window: the admission instrument emitted nothing. "
                "That is not a measurement of zero (I7)."
            ),
            columns=("outcome", "reason", "task_kind", "count"),
        )
    rows = [
        {"outcome": outcome, "reason": reason, "task_kind": task_kind, "count": count}
        for (outcome, reason, task_kind), count in sorted(rows_counter.items(), key=lambda item: -item[1])
    ]
    skipped = sum(count for (outcome, _, _), count in rows_counter.items() if outcome == "skipped")
    table = Table(
        "t16",
        "T16. Memory admission: reason × task_kind",
        "log",
        "memory_extract.skipped / admitted / profile_capture / profile_slot_answer rows",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("outcome", "reason", "task_kind", "count"),
        rows=rows,
        data={"skipped": skipped, "admitted": admitted},
    )
    table.notes.append(
        "Admission is what decides whether a stated name becomes a fact (D3). After D3 the skip "
        "table is the *deny list*: `use_memory_disabled`, `no_user_text`, `choice_payload`. A "
        "`task_kind:*` skip is pre-D3 evidence (window 18.11–21.11): the capture predates the "
        "inversion, when the turn's kind could deny the job on the very turn the user said the name.",
    )
    return table


def table_t17(ctx: Ctx) -> Table:
    """A1(i): coverage at success — how much was read when the worker claimed success."""
    worker_events = [ev for ev in _only(ctx.events, "agent.worker.execution") if (_s(ev, "transport_status") or "") == "success"]
    success_events = [ev for ev in worker_events if (_s(ev, "worker_status") or "") == "success"]
    unmeasured = [ev for ev in worker_events if (_s(ev, "worker_status") or "") == "unmeasured"]
    if not success_events:
        return Table(
            "t17",
            "T17. Worker coverage at measured success",
            "log",
            "agent.worker.execution rows with worker_status=success",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail=(
                f"0 measured success rows ({len(worker_events)} transport-success rows, "
                f"{len(unmeasured)} of them unmeasured): nothing measured, not zero coverage (I7)."
            ),
            columns=(
                "turn_id",
                "worker_status",
                "coverage_units_read",
                "coverage_units_total",
                "read_share",
                "partial_read",
                "confidence",
            ),
        )
    rows: list[dict[str, object]] = []
    partial = 0
    unknown = 0
    self_report = 0
    for ev in success_events:
        read = _n(ev, "coverage_units_read")
        total = _n(ev, "coverage_units_total")
        share = (read / total) if read is not None and total is not None and total > 0 else None
        if total is None:
            unknown += 1
        is_partial = int(total is not None and total > 0 and read is not None and read < total)
        partial += is_partial
        source = _s(ev, "confidence_source") or "n/a"
        if source == "llm_self_report":
            # Pre-F2 rows: the number is the model's own estimate, and reading it as a
            # measurement is exactly the defect this table reported. Counted, not hidden.
            self_report += 1
        rows.append(
            {
                "turn_id": _turn(ev) or "?",
                "worker_status": _s(ev, "worker_status") or "n/a",
                "coverage_units_read": read,
                "coverage_units_total": total,
                "read_share": share,
                "partial_read": is_partial,
                "confidence": _f(ev, "confidence"),
                "confidence_source": source,
                "llm_confidence": _f(ev, "llm_confidence"),
            },
        )
    table = Table(
        "t17",
        "T17. Worker coverage at measured success",
        "log",
        "agent.worker.execution rows with worker_status=success",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=(
            "turn_id",
            "worker_status",
            "coverage_units_read",
            "coverage_units_total",
            "read_share",
            "partial_read",
            "confidence",
            "confidence_source",
            "llm_confidence",
        ),
        rows=rows,
        data={
            "success_rows": len(success_events),
            "transport_success_rows": len(worker_events),
            "unmeasured_success_transport": len(unmeasured),
            "partial_read_success": partial,
            "unknown_total": unknown,
            "self_report_confidence_success": self_report,
            "coverage_scored_success": len(success_events) - self_report,
        },
    )
    table.notes.append(
        "A success whose own coverage is N<M is the F2 defect. On rows with "
        "`confidence_source=coverage` the `confidence` field is the deterministic "
        "`Coverage.confidence(weights)` score (SPEC-001 §5), so a partial read cannot present "
        "as a full answer; `llm_confidence` keeps the model's own estimate next to it. Rows "
        "still carrying `confidence_source=llm_self_report` predate the F2 fix in "
        "`nodes.py::_record_worker_execution` — read them as historical, not as the current "
        "instrument.",
    )
    if unmeasured:
        table.notes.append(
            f"{len(unmeasured)} transport-success turns carry worker_status=unmeasured: they are excluded "
            "from the success count instead of inheriting success from the transport.",
        )
    if unknown:
        table.notes.append(f"coverage_units_total is None on {unknown} rows: the share is excluded, not zero.")
    return table


def table_t18(ctx: Ctx) -> Table:
    """A1(j): finish_reason per agent and the share of ``length`` stops."""
    results = _only(ctx.events, "harness.llm_result")
    calls = _only(ctx.events, "harness.llm_call")
    if not results:
        return Table(
            "t18",
            "T18. Finish reason per agent",
            "log",
            "harness.llm_result rows",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail=(
                "0 harness.llm_result rows: the stop-reason instrument emitted nothing "
                "(it is DEBUG except for truncation). That is not a measurement of zero truncations."
            ),
            columns=("agent", "results", "length", "length_share", "other_reasons"),
        )
    per_agent: dict[str, Counter[str]] = defaultdict(Counter)
    for ev in results:
        per_agent[_s(ev, "agent") or "?"][_s(ev, "finish_reason") or "unknown"] += 1
    rows: list[dict[str, object]] = []
    for agent, reasons in sorted(per_agent.items(), key=lambda item: -sum(item[1].values())):
        total = sum(reasons.values())
        length = reasons.get("length", 0)
        others = ", ".join(f"{reason}×{count}" for reason, count in reasons.most_common() if reason != "length") or "—"
        rows.append(
            {
                "agent": agent,
                "results": total,
                "length": length,
                "length_share": round(length / total, 4) if total else None,
                "other_reasons": others,
            },
        )
    table = Table(
        "t18",
        "T18. Finish reason per agent",
        "log",
        "harness.llm_result rows grouped by agent",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("agent", "results", "length", "length_share", "other_reasons"),
        rows=rows,
        data={
            "results": len(results),
            "calls": len(calls),
            "length": sum(1 for ev in results if (_s(ev, "finish_reason") or "") == "length"),
        },
    )
    if not calls:
        table.status = "partial"
        table.detail = "no harness.llm_call in this window: the result rows have no attempt denominator."
    table.notes.append(
        "A `length` stop is the F1 symptom: the completion budget was estimated below the real JSON "
        "(src/palatium_ai/application/agents/harness.py:211-233). `results < calls` means some calls "
        "produced no result row at all.",
    )
    return table


def table_t19(ctx: Ctx) -> Table:
    """A1(k): embedding batch size and calls per turn."""
    requests = _only(ctx.events, "Embedding request")
    responses = [ev for ev in ctx.events if ev.name.startswith("Embedding response")]
    if not requests:
        return Table(
            "t19",
            "T19. Embeddings: batch size and calls per turn",
            "log",
            "Embedding request / Embedding response rows",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail=(
                "0 Embedding request rows: embeddings are logged at DEBUG "
                "(src/palatium_ai/infrastructure/embeddings/litellm_adapter.py:96-104), so this window "
                "ran at INFO or made no embedding calls. Not a measurement of zero."
            ),
            columns=("turn", "requests", "texts_total", "first_ts", "last_ts"),
        )
    distribution: Counter[str] = Counter()
    per_turn: dict[str, list[Event]] = defaultdict(list)
    unattributed = 0
    for ev in requests:
        texts = _n(ev, "texts_count")
        distribution[str(texts) if texts is not None else "unknown"] += 1
        turn = _s(ev, "session_id") or _turn(ev) or _s(ev, "trace_id")
        if turn is None:
            unattributed += 1
            continue
        per_turn[turn].append(ev)
    rows: list[dict[str, object]] = []
    for turn, events in sorted(per_turn.items(), key=lambda item: -len(item[1])):
        ordered = sorted(events, key=lambda ev: ev.ts or datetime.min.replace(tzinfo=UTC))
        rows.append(
            {
                "turn": turn,
                "requests": len(ordered),
                "texts_total": sum(_n(ev, "texts_count") or 0 for ev in ordered),
                "first_ts": ordered[0].ts.isoformat() if ordered[0].ts else "n/a",
                "last_ts": ordered[-1].ts.isoformat() if ordered[-1].ts else "n/a",
            },
        )
    table = Table(
        "t19",
        "T19. Embeddings: batch size and calls per turn",
        "log",
        "Embedding request rows grouped by session/turn, with response count",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("turn", "requests", "texts_total", "first_ts", "last_ts"),
        rows=rows,
        data={
            "requests": len(requests),
            "responses": len(responses),
            "texts_count_distribution": dict(sorted(distribution.items())),
            "always_single_text": all(value == "1" for value in distribution),
            "max_calls_per_turn": max((len(events) for events in per_turn.values()), default=0),
            "unattributed_requests": unattributed,
        },
    )
    table.notes.append(
        "A1(k): `texts_count=1` on every request means the adapter is called once per text. "
        "The evidence shape (three calls inside two seconds) is visible as `requests` per turn.",
    )
    if unattributed:
        table.notes.append(
            f"{unattributed} requests carry no session/turn/trace: they are counted, but they are not "
            "attributed to a turn and do not enter `max_calls_per_turn`.",
        )
    return table


def table_t20(ctx: Ctx) -> Table:
    """A1(l): who still calls with ``response_format=text`` (structured-output escape)."""
    calls = _only(ctx.events, "harness.llm_call")
    text_calls = [ev for ev in calls if (_s(ev, "response_format") or "").lower() == "text"]
    if not calls:
        return Table(
            "t20",
            "T20. response_format=text: agent × prompt_version",
            "log",
            "harness.llm_call rows",
            f"whole container log ({ctx.container_label})",
            ctx.collected_at,
            status="no_data",
            detail="0 harness.llm_call rows in this window: no format decision to audit (I7).",
            columns=("agent", "agent_role", "prompt_version", "calls"),
        )
    counter: Counter[tuple[str, str, str]] = Counter()
    for ev in text_calls:
        counter[
            (
                _s(ev, "agent") or "?",
                _s(ev, "agent_role") or "?",
                _s(ev, "prompt_version") or "n/a",
            )
        ] += 1
    rows = [
        {"agent": agent, "agent_role": role, "prompt_version": version, "calls": count}
        for (agent, role, version), count in sorted(counter.items(), key=lambda item: -item[1])
    ]
    table = Table(
        "t20",
        "T20. response_format=text: agent × prompt_version",
        "log",
        "harness.llm_call rows whose response_format is text",
        f"whole container log ({ctx.container_label})",
        ctx.collected_at,
        columns=("agent", "agent_role", "prompt_version", "calls"),
        rows=rows,
        data={"text_calls": len(text_calls), "all_calls": len(calls)},
    )
    table.notes.append(
        "A `text` call bypasses the JSON-schema gate (I9). The audit lists it per agent and prompt "
        "version instead of assuming the formatter is the only one.",
    )
    if not text_calls:
        table.notes.append("Every call in this window used a structured format.")
    return table


# ── verdict ──────────────────────────────────────────────────────────────────────


def build_verdict(t7: Table, t13: Table) -> dict[str, object]:
    t7_ok = t7.status == "ok"
    t13_ok = t13.status == "ok"
    data = t7.data
    turns = _int(data.get("turns")) or 0
    success = _int(data.get("success_turns")) or 0
    unmeasured = _int(data.get("success_unmeasured")) or 0
    measured = _int(data.get("measured_turns")) or 0
    corrupted = sum(_int(row.get("occurrences")) or 0 for row in t13.rows) if t13_ok else None
    if not t7_ok:
        false_zero_answer = "unmeasured"
        false_zero_statement = f"checkpoint source unavailable: {t7.detail}"
    elif unmeasured:
        false_zero_answer = "reproducible"
        false_zero_statement = (
            f"{unmeasured} of {success} checkpointed successes carry worker_result=None: "
            "the 'success with 0 findings' line is a projection of AgentOutput, not a measured verdict."
        )
    else:
        false_zero_answer = "not_reproducible"
        false_zero_statement = f"all {success} checkpointed successes carry a measured WorkerResult."
    return {
        "false_success_zero": {
            "answer": false_zero_answer,
            "success_turns": success,
            "success_without_worker_result": unmeasured,
            "share": _pct(unmeasured, success),
            "statement": false_zero_statement,
        },
        "phone_redaction": {
            "answer": "reproducible" if corrupted else ("not_reproducible" if t13_ok else "unmeasured"),
            "corrupted_values": corrupted,
            "statement": (
                f"{corrupted} id-shaped values carry a redaction token in this window."
                if t13_ok
                else f"log unavailable or holds no events: {t13.detail}"
            ),
        },
        "measured_turns": {
            "answer": "measured" if measured else ("none_measured" if t7_ok else "unmeasured"),
            "turns": turns,
            "measured": measured,
            "share": _pct(measured, turns) if t7_ok else "n/a",
            "statement": (
                f"{measured} of {turns} checkpointed turns carry a WorkerResult."
                if t7_ok
                else f"checkpoint source unavailable: {t7.detail}"
            ),
        },
    }


def build_defects(tables: dict[str, Table], verdict: dict[str, object]) -> list[dict[str, str]]:
    """Prioritised defect list derived only from the measured numbers above."""
    defects: list[dict[str, str]] = []

    def add(priority: str, title: str, evidence: str) -> None:
        defects.append({"priority": priority, "defect": title, "evidence": evidence})

    t7 = tables["t7"]
    if t7.status == "ok":
        false_zero = verdict["false_success_zero"]
        assert isinstance(false_zero, dict)  # noqa: S101 — shape fixed by build_verdict
        if int(false_zero.get("success_without_worker_result", 0)):
            add(
                "P0",
                "Worker telemetry prints a zero/status that is not the measured WorkerResult",
                (
                    f"T7: {false_zero['success_without_worker_result']}/{false_zero['success_turns']} successes "
                    "unmeasured; T8 shows the projection attributes"
                ),
            )
        measured = verdict["measured_turns"]
        assert isinstance(measured, dict)  # noqa: S101
        if (_int(measured.get("measured")) or 0) == 0:
            add(
                "P0",
                "Evidence measurement never ran on the live path: `palatium_worker_evidence_total` has no series",
                "T7 measured=0; producer is agent_bridge._measured_worker_result, which returns None without an attachment body",
            )
    t13 = tables["t13"]
    corrupted_values = sum(_int(row.get("occurrences")) or 0 for row in t13.rows)
    if t13.status == "ok" and corrupted_values:
        add(
            "P0",
            "A redaction token landed on an identifier",
            "T13 field counts; reproduce through the processor chain before touching detectors",
        )
    elif t13.status == "ok":
        add(
            "info",
            "`task_id=<phone>` does not reproduce in this window",
            "T13 count=0: treat as historical until an artifact shows it",
        )
    else:
        add(
            "P1",
            "The `<phone>` question is unanswerable on this window",
            f"T13 {t13.status}: {t13.detail or 'no events to test the redaction chain on'}",
        )
    t4 = tables["t4"]
    if t4.rows:
        add("P1", "One trace_id spans several turn ids", f"T4: {len(t4.rows)} traces; trace_id cannot key a turn (I14)")
    t2 = tables["t2"]
    if t2.status == "ok" and any(row.get("delta") == "role_not_seen_in_cost_log" for row in t2.rows):
        add(
            "P1",
            "Cost record and call counter disagree for at least one agent",
            "T2 deltas; check log level before calling it a lost record",
        )
    if t2.status == "ok" and any(row.get("trace_id") == "no_trace" for row in t2.rows):
        add(
            "P1",
            "Some LLM calls carry neither trace_id nor turn_id",
            "T2 'no_trace' rows: cost lands in the day bucket but cannot be attributed to a turn",
        )
    t11 = tables["t11"]
    if t11.status == "ok" and t11.rows:
        add("P2", "attachment_map is not separable in metrics", "T11 calls carry agent_role=researcher")
    elif t11.status == "no_data":
        add(
            "info",
            "The attachment_map double call is not in this window",
            "T11 no_data: the quoted 10:28:34.742/.765 burst needs its own captured artifact",
        )
    t1 = tables["t1"]
    if any(row.get("level") == "agent" for row in t1.rows):
        add(
            "P2",
            "Cost is not attributable per agent name, only per role",
            "T1: metrics label `agent` is config.role (harness.py:380-386)",
        )
    t6 = tables["t6"]
    if any(str(row.get("metric")) == "slots_max" and (_int(row.get("value")) or 0) > 8 for row in t6.rows):
        add("P1", "Scratchpad blob keeps more slots than the read window", "T6 slots_max > 8: cap is applied on read only")
    return defects


# ── rendering ────────────────────────────────────────────────────────────────────


def _cell(value: object) -> str:
    if value is None:
        return "—"
    rendered = str(value).replace("|", "\\|").replace("\n", " ")
    return rendered or "—"


def _render_table_section(table: Table, *, level: int) -> list[str]:
    """One table as markdown, with its own provenance line (A1 contract)."""
    lines: list[str] = [f"{'#' * level} {table.title}", ""]
    lines.append(
        f"`source`: {table.source} · `scope`: {table.scope} · `window`: {table.window} · "
        f"`collected_at`: {table.collected_at} · `row_count`: {table.row_count} · `status`: {table.status}",
    )
    if table.detail:
        lines.append("")
        lines.append(f"_{table.detail}_")
    lines.append("")
    if table.rows and table.columns:
        lines.append("| " + " | ".join(table.columns) + " |")
        lines.append("|" + "|".join("---" for _ in table.columns) + "|")
        lines.extend("| " + " | ".join(_cell(row.get(column)) for column in table.columns) + " |" for row in table.rows)
    elif not table.rows:
        lines.append("_no rows_")
    if table.notes:
        lines.append("")
        lines.extend(f"- {note}" for note in table.notes)
    if table.data:
        lines.append("")
        lines.append(f"`data`: `{json.dumps(_json_safe(table.data), ensure_ascii=False, sort_keys=True)}`")
    lines.append("")
    return lines


def render_markdown(
    tables: dict[str, Table],
    verdict: dict[str, object],
    defects: list[dict[str, str]],
    meta: dict[str, object],
    *,
    title: str = "Harness audit",
) -> str:
    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(
        "Read-only audit of the agent harness instruments (H0). The script that produced this file is "
        "`scripts/audit_harness.py`; the raw layer lives in `artifacts/` and is gitignored. "
        "No row here is a target: each one names its own source and window.",
    )
    lines.append("")
    lines.append("## How to read this")
    lines.append("")
    lines.append(
        "- `source_unavailable` / `no_data` / `partial` are **findings**, not empty tables: the instrument "
        "could not be read or held no events, so the number is unknown — never zero (I7).\n"
        "- Shares are computed inside one source. Sums are not added across sources or windows.\n"
        "- Identifiers are kept; user utterances and document quotes are not copied here.\n"
        "- Every table header carries `source`, `scope`, `window`, `collected_at`, `row_count`.",
    )
    lines.append("")
    lines.append("## Verdict on the instruments")
    lines.append("")
    for key, label in (
        ("false_success_zero", "a) false `success` + 0 findings"),
        ("phone_redaction", "b) `task_id=<phone>`"),
        ("measured_turns", "c) turns actually measured"),
    ):
        item = verdict.get(key)
        assert isinstance(item, dict)  # noqa: S101 — shape fixed by build_verdict
        lines.append(f"**{label}** — `{item.get('answer')}`. {item.get('statement')}")
        lines.append("")
    lines.append("## Defects by priority")
    lines.append("")
    lines.append("| Priority | Defect | Evidence |")
    lines.append("|---|---|---|")
    lines.extend(f"| {defect['priority']} | {defect['defect']} | {defect['evidence']} |" for defect in defects)
    lines.append("")
    lines.append(
        f"_Sources: log={meta.get('log_source')}; metrics={meta.get('metrics_source')}; "
        f"redis={meta.get('redis_source')}; postgres={meta.get('pg_source')}._"
    )
    lines.append("")
    for table in tables.values():
        lines.extend(_render_table_section(table, level=2))
    lines.append("---")
    lines.append("")
    lines.append(
        "Generated by `scripts/audit_harness.py`. Branch and commit are the operator's: this file changes "
        "no `src/` and no state.",
    )
    lines.append("")
    return "\n".join(lines)


def render_runs_markdown(runs: list[Run], *, title: str) -> str:
    """Multi-log report: one section per window, never a cross-window total."""
    lines: list[str] = [f"# {title}", ""]
    lines.append(
        "Read-only audit over several log windows. Each run is one window and one `collected_at`; "
        "shares are computed inside a run, and **no row is summed across runs** (A1).",
    )
    lines.append("")
    lines.append("## How to read this")
    lines.append("")
    lines.append(
        "- Every table repeats `source`, `scope`, `window`, `collected_at`, `row_count`, `status`.\n"
        "- `source_unavailable` / `no_data` / `partial` are findings, not empty tables (I7).\n"
        "- A defect that appears in one run is cited by that run; the same defect in two runs is "
        "two independent observations, not a doubled count.",
    )
    lines.append("")
    for index, run in enumerate(runs, 1):
        meta = run.meta
        lines.append(f"## Run {index} — `{run.window}`")
        lines.append("")
        lines.append(
            f"`log_source`: {meta.get('log_source')} · `day`: {meta.get('day')} · "
            f"`parsed_events`: {meta.get('parsed_events')} · `skipped_lines`: {meta.get('skipped_lines')} · "
            f"`collected_at`: {meta.get('collected_at')}",
        )
        lines.append("")
        for table in run.tables.values():
            lines.extend(_render_table_section(table, level=3))
    lines.append("---")
    lines.append("")
    lines.append(
        "Generated by `scripts/audit_harness.py`. Branch and commit are the operator's: this file changes "
        "no `src/` and no state.",
    )
    lines.append("")
    return "\n".join(lines)


def _json_safe(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ── CLI ──────────────────────────────────────────────────────────────────────────


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only harness audit (H0).")
    parser.add_argument(
        "--from-docker",
        nargs="?",
        const=DEFAULT_CONTAINER,
        default=None,
        help="container name (default when flag given without value: %(const)s)",
    )
    parser.add_argument(
        "--from-file",
        type=Path,
        nargs="+",
        default=None,
        help="one or more log files; several files are separate windows in one report",
    )
    parser.add_argument("--metrics-url", default=None, help="Prometheus text endpoint")
    parser.add_argument(
        "--redis-url",
        default=_env_default(_REDIS_URL_ENV),
        help="Redis URL for the daily cost buckets (default: AUDIT_REDIS_URL)",
    )
    parser.add_argument(
        "--pg-dsn",
        default=_env_default(_PG_DSN_ENV),
        help="Postgres DSN with checkpoints + memory.entries (default: AUDIT_PG_DSN)",
    )
    parser.add_argument("--pg-limit", type=int, default=2000, help="checkpoints to decode, newest first")
    parser.add_argument("--day", default=None, help="cost bucket day (default: log date or today, UTC)")
    parser.add_argument("--out-json", type=Path, default=None, help="raw layer (gitignored)")
    parser.add_argument("--out-md", type=Path, default=None, help="tracked aggregate report")
    parser.add_argument("--quiet", action="store_true", help="summary on stdout only")
    return parser.parse_args(argv)


def _resolve_day(explicit: str | None, events: list[Event]) -> str:
    if explicit:
        return explicit
    dates = sorted({ev.ts.astimezone(UTC).strftime("%Y-%m-%d") for ev in events if ev.ts is not None})
    return dates[-1] if dates else datetime.now(UTC).strftime("%Y-%m-%d")


BUILDERS: tuple[Any, ...] = (
    table_t1,
    table_t2,
    table_t3,
    table_t4,
    table_t5,
    table_t6,
    table_t7,
    table_t8,
    table_t9,
    table_t10,
    table_t11,
    table_t12,
    table_t13,
    table_t14,
    table_t15,
    table_t16,
    table_t17,
    table_t18,
    table_t19,
    table_t20,
)


@dataclass(frozen=True, slots=True)
class Instruments:
    """Sources read once per invocation: they describe a process, not one log window."""

    metrics: list[MetricSample]
    metrics_source: Source
    pg: dict[str, object]
    pg_source: Source


@dataclass(slots=True)
class Run:
    """One log window and everything measured inside it. Never merged with another run."""

    window: str
    log_source: Source
    events: list[Event]
    skipped: int
    tables: dict[str, Table]
    verdict: dict[str, object]
    defects: list[dict[str, str]]
    meta: dict[str, object]
    metrics_series: int
    redis_keys: list[str]

    def as_dict(self) -> dict[str, object]:
        return {
            "meta": self.meta,
            "verdict": self.verdict,
            "defects": self.defects,
            "tables": {key: table.as_dict() for key, table in self.tables.items()},
            "raw": {
                "event_census": dict(sorted(Counter(ev.name for ev in self.events).items())),
                "levels": dict(sorted(Counter(ev.level for ev in self.events).items())),
                "metrics_total_series": self.metrics_series,
                "redis_keys": self.redis_keys,
                "encoding_counts": encoding_facts(self.events)[0],
                "encoding_samples_hex": encoding_facts(self.events)[1],
            },
        }


def _audit_log_run(
    *,
    lines: list[str],
    log_source: Source,
    window: str,
    collected_at: str,
    day_override: str | None,
    instruments: Instruments,
    redis_url: str | None,
) -> Run:
    """Run every table over one log window. A broken source never hides the others."""
    events, skipped = parse_log(lines)
    if log_source.available and not events:
        log_source = Source(
            log_source.key,
            "no_data",
            f"0 harness events parsed from {len(lines)} lines ({log_source.detail}); "
            "an empty instrument is not a measurement of zero",
        )

    day = _resolve_day(day_override, events)

    if redis_url:
        redis_payload, redis_source = read_redis(redis_url, day)
    else:
        redis_payload, redis_source = {}, Source("redis", "source_unavailable", "no --redis-url/AUDIT_REDIS_URL given")

    if not log_source.available:
        events, lines = [], []
    metrics = instruments.metrics if instruments.metrics_source.available else []
    pg = instruments.pg if instruments.pg_source.available else {}

    ctx = Ctx(
        events=events,
        lines=lines,
        collected_at=collected_at,
        log_source=log_source,
        metrics=metrics,
        metrics_source=instruments.metrics_source,
        redis=redis_payload,
        redis_source=redis_source,
        pg=pg,
        pg_source=instruments.pg_source,
        day=day,
        container_label=window,
        skipped_lines=skipped,
    )

    tables: dict[str, Table] = {}
    for builder in BUILDERS:
        try:
            table = builder(ctx)
        except Exception as exc:  # noqa: BLE001 — one broken source must not hide the other nineteen
            table = _unavailable(
                builder.__name__,
                builder.__name__,
                "unknown",
                "unknown",
                detail=f"builder raised {type(exc).__name__}: {exc}",
                collected_at=collected_at,
            )
        if table.source.startswith("log"):
            if not log_source.available:
                table = _unavailable(
                    table.key, table.title, table.source, table.scope, detail=log_source.detail, collected_at=collected_at
                )
            elif log_source.status == "no_data":
                table.status = "no_data"
                table.detail = log_source.detail
                table.window = "n/a"
        tables[table.key] = table

    verdict = build_verdict(tables["t7"], tables["t13"])
    defects = build_defects(tables, verdict)
    meta: dict[str, object] = {
        "collected_at": collected_at,
        "day": day,
        "log_window": window,
        "log_source": f"{log_source.status}: {log_source.detail}",
        "metrics_source": f"{instruments.metrics_source.status}: {instruments.metrics_source.detail}",
        "redis_source": f"{redis_source.status}: {redis_source.detail}",
        "pg_source": f"{instruments.pg_source.status}: {instruments.pg_source.detail}",
        "parsed_events": len(events),
        "skipped_lines": skipped,
    }
    return Run(
        window=window,
        log_source=log_source,
        events=events,
        skipped=skipped,
        tables=tables,
        verdict=verdict,
        defects=defects,
        meta=meta,
        metrics_series=len(metrics),
        redis_keys=[str(key) for key in _as_list(redis_payload.get("keys"))],
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    collected_at = _now_iso()

    if args.from_file is not None and args.from_docker is not None:
        print("error: --from-file and --from-docker are mutually exclusive", file=sys.stderr)
        return 2
    if args.from_file is None and args.from_docker is None:
        print("error: one of --from-file / --from-docker is required", file=sys.stderr)
        return 2

    if args.from_file is not None:
        inputs: list[tuple[str, list[str], Source]] = [(str(path), *read_log_file(path)) for path in args.from_file]
    else:
        container_label = str(args.from_docker or DEFAULT_CONTAINER)
        inputs = [(container_label, *read_docker_logs(container_label))]

    if args.metrics_url:
        metrics, metrics_source = read_metrics(args.metrics_url)
    else:
        metrics, metrics_source = [], Source("metrics", "source_unavailable", "no --metrics-url given")
    if args.pg_dsn:
        pg, pg_source = read_postgres(args.pg_dsn, args.pg_limit)
    else:
        pg, pg_source = {}, Source("postgres", "source_unavailable", "no --pg-dsn/AUDIT_PG_DSN given")
    instruments = Instruments(metrics=metrics, metrics_source=metrics_source, pg=pg, pg_source=pg_source)

    runs = [
        _audit_log_run(
            lines=lines,
            log_source=log_source,
            window=window,
            collected_at=collected_at,
            day_override=args.day,
            instruments=instruments,
            redis_url=args.redis_url,
        )
        for window, lines, log_source in inputs
    ]

    if len(runs) == 1:
        artifact: dict[str, object] = runs[0].as_dict()
    else:
        artifact = {
            "meta": {
                "collected_at": collected_at,
                "runs": len(runs),
                "sources": [run.window for run in runs],
                "note": "one section per log window; no number is summed across runs",
            },
            "runs": [run.as_dict() for run in runs],
        }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(_json_safe(artifact), ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        title = f"Harness audit — {collected_at[:10]}"
        if len(runs) == 1:
            run = runs[0]
            text = render_markdown(run.tables, run.verdict, run.defects, run.meta, title=title)
        else:
            text = render_runs_markdown(runs, title=title)
        args.out_md.write_text(text, encoding="utf-8")

    if not args.quiet:
        for run in runs:
            print(f"log: {run.window}: {run.log_source.status} ({run.log_source.detail})")
            print(
                f"metrics: {run.meta['metrics_source']}; redis: {run.meta['redis_source']}; postgres: {run.meta['pg_source']}",
            )
            print(f"events parsed: {len(run.events)} (skipped {run.skipped} lines)")
            for table in run.tables.values():
                print(f"  {table.key}: {table.status:18} rows={table.row_count:<4} {table.title}")
            print(f"verdict: {json.dumps(_json_safe(run.verdict), ensure_ascii=False)}")
    return 0 if all(run.log_source.available for run in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
