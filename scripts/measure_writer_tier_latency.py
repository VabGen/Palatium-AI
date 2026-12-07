#!/usr/bin/env python
r"""Writer-tier latency measure: small vs mid by turn class (ADR 0028 stage 4 / B).

Does **not** enable mid in product code. Prefers ``turns.jsonl`` (kind) joined with
``logs.jsonl`` (``hop_ms.formatter``). Requires provenance that proves gateway cache bypass.

Usage::

    uv run python scripts/measure_writer_tier_latency.py \
      --log artifacts/writer-tier/.../small/logs.jsonl \
      --turns artifacts/writer-tier/.../small/turns.jsonl \
      --provenance artifacts/writer-tier/.../small/provenance.json \
      --tier small --out artifacts/writer-tier/.../small/metrics.json
"""

from __future__ import annotations

import argparse
import json
import sys

from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from palatium_ai.domain.sla.gates import percentile

HOP_EVENT = "agent.turn.hops"
WRITER_NODE = "formatter"
DEFAULT_MIN_SAMPLES = 50


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line[0] not in "{[":
                # Scenario logs mix JSON events with plain diagnostic lines
                # (e.g. blocked deserialization notices). Skip non-objects.
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                rows.append(payload)
    return rows


def _require_cache_bypass(provenance: dict[str, Any]) -> None:
    bypass = str(provenance.get("cache_bypass") or provenance.get("cache") or "").strip().lower()
    if not bypass or bypass in {"none", "default", "enabled"}:
        raise SystemExit(
            "provenance must document gateway cache bypass "
            "(e.g. cache_bypass='extra_body cache no-cache'); refuse uncalibrated series"
        )


def _formatter_ms_by_task(log_rows: list[dict[str, Any]]) -> dict[str, float]:
    by_task: dict[str, float] = {}
    for row in log_rows:
        event = str(row.get("event") or row.get("message") or "")
        if event != HOP_EVENT:
            continue
        task_id = str(row.get("task_id") or "")
        if not task_id or "warmup" in task_id.lower():
            continue
        hop_ms = row.get("hop_ms")
        if not isinstance(hop_ms, dict):
            continue
        raw = hop_ms.get(WRITER_NODE)
        if raw is None:
            continue
        by_task[task_id] = float(raw)
    return by_task


def _collect_by_kind(
    *,
    turns: list[dict[str, Any]],
    formatter_by_task: dict[str, float],
) -> dict[str, list[float]]:
    by_kind: dict[str, list[float]] = defaultdict(list)
    for row in turns:
        task_id = str(row.get("task_id") or "")
        if "warmup" in task_id.lower() or "warmup" in str(row.get("thread_id") or "").lower():
            continue
        kind = str(row.get("kind") or "unknown")
        ms = formatter_by_task.get(task_id)
        if ms is None:
            total = row.get("hop_total_ms")
            if isinstance(total, (int, float)):
                ms = float(total)
            else:
                continue
        by_kind[kind].append(ms)
    return dict(by_kind)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--turns", type=Path, default=None, help="scenario turns.jsonl with kind")
    parser.add_argument("--provenance", type=Path, required=True)
    parser.add_argument("--tier", choices=("small", "mid"), required=True)
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    provenance = json.loads(args.provenance.read_text(encoding="utf-8"))
    _require_cache_bypass(provenance)
    log_rows = _load_jsonl(args.log)
    turns_path = args.turns or args.log.parent / "turns.jsonl"
    turns = _load_jsonl(turns_path)
    formatter_by_task = _formatter_ms_by_task(log_rows)
    by_kind = _collect_by_kind(turns=turns, formatter_by_task=formatter_by_task)
    if not by_kind and formatter_by_task:
        by_kind = {"unknown": list(formatter_by_task.values())}

    classes: dict[str, Any] = {}
    total_n = 0
    for kind, samples in sorted(by_kind.items()):
        n = len(samples)
        total_n += n
        entry = {
            "n": n,
            "p50_ms": percentile(samples, pct=50) if n else None,
            "p95_ms": percentile(samples, pct=95) if n else None,
            "under_min_samples": n < args.min_samples,
        }
        classes[kind] = entry
        flag = "NOISE" if entry["under_min_samples"] else "ok"
        print(f"{args.tier:5s} {kind:28s} n={n:4d} p50={entry['p50_ms']} p95={entry['p95_ms']} [{flag}]")

    payload = {
        "suite": "writer_tier_latency",
        "recorded_at": datetime.now(UTC).isoformat(),
        "tier": args.tier,
        "min_samples": args.min_samples,
        "total_writer_samples": total_n,
        "provenance": provenance,
        "classes": classes,
        "acceptance": {
            "social_p95_mid_not_worse_than_small": "compare small vs mid metrics.json after both runs",
            "document_under_row_latency_budget_after_d10": "policy.yaml latency_budget_ms per kind",
            "degradation_share_not_up": "join palatium_intent_degraded_total / llm_fallback vs small",
        },
        "enablement": "mid wiring stays off until owner OK after this measure + quality compare",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} (total_n={total_n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
