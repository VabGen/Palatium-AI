#!/usr/bin/env python
r"""Run small vs mid writer-tier battery (ADR 0028 stage 4 / B).

Invokes ``run_scenarios.py`` twice with ``cache-bypass`` + ``formatter-tier=…``,
writes provenance, then builds latency metrics and quality COMPARE.md.

Usage (PowerShell)::

    $env:PALATIUM_SCENARIO_EXPERIMENTS='1'
    uv run python scripts/run_writer_tier_battery.py --env-file env/.env

Does not enable mid in product code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

from datetime import UTC, datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_OUT = _ROOT / "artifacts" / "writer-tier"
_SCENARIOS = _ROOT / "scenarios" / "writer_tier"

_USER_RE = re.compile(r"\*\*user:\*\*\s*(.+?)(?=\n\n|\n\*\*assistant:\*\*)", re.DOTALL)
_ASST_RE = re.compile(r"\*\*assistant:\*\*\s*(.+?)(?=\n\n|\n`|\n###|\n## |\Z)", re.DOTALL)
_SCENARIO_RE = re.compile(r"^##\s+(\S+)\s+—", re.MULTILINE)
_CLASS_BY_ID = {
    "writer-tier-social-greet": "social",
    "writer-tier-document-brief": "document",
    "writer-tier-continuation-detail": "continuation",
}


def _run_tier(*, tier: str, out_dir: Path, env_file: Path, repeat: int, warmup: bool) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(_ROOT / "scripts" / "run_scenarios.py"),
        "--live",
        "--env-file",
        str(env_file),
        "--scenarios-dir",
        str(_SCENARIOS),
        "--repeat",
        str(repeat),
        "--out-dir",
        str(out_dir),
        "--experiment",
        "cache-bypass",
        "--experiment",
        f"formatter-tier={tier}",
    ]
    if warmup:
        cmd.append("--warmup")
    env = os.environ.copy()
    env["PALATIUM_SCENARIO_EXPERIMENTS"] = "1"
    print(f"\n=== battery tier={tier} → {out_dir} ===", flush=True)
    completed = subprocess.run(cmd, cwd=_ROOT, env=env, check=False)  # noqa: S603 — fixed argv, no shell
    if completed.returncode not in {0, 1}:
        # 1 = scenario check failures; still keep artifacts for latency/quality.
        raise SystemExit(f"run_scenarios failed with code {completed.returncode} for tier={tier}")
    return out_dir


def _write_provenance(*, out_dir: Path, tier: str, started: datetime, finished: datetime, repeat: int) -> Path:
    meta_path = out_dir / "run_meta.json"
    meta: dict[str, object] = {}
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    cache_bypass = str(meta.get("cache_bypass") or "")
    if "no-cache" not in cache_bypass.lower():
        cache_bypass = "extra_body={'cache': {'no-cache': True}} (scenario_experiments.install_cache_bypass)"
    local = started.astimezone()
    payload = {
        "label": f"writer-tier-{tier}",
        "artifact_source": str(out_dir),
        "cache_bypass": cache_bypass,
        "gateway_cache": "bypassed per request; RESPONSE_CACHE_ENABLED=false in the runner",
        "formatter_tier_forced": tier,
        "repeat": repeat,
        "run_window": {
            "started_at_utc": started.isoformat(),
            "finished_at_utc": finished.isoformat(),
            "local_offset": local.strftime("%z"),
            "local_time": local.strftime("%Y-%m-%d %H:%M:%S"),
            "local_hour": local.hour,
            "weekday": local.strftime("%A"),
            "duration_seconds": round((finished - started).total_seconds(), 1),
        },
        "load_notes": "single-process scenario runner; no parallel background load probe",
        "experiments": meta.get("experiments") or [f"formatter-tier={tier}", "cache-bypass"],
    }
    path = out_dir / "provenance.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _extract_quality_cases(dialogue: Path, *, tier: str, dest: Path) -> int:
    text = dialogue.read_text(encoding="utf-8")
    dest.mkdir(parents=True, exist_ok=True)
    sections = _SCENARIO_RE.split(text)
    # split → [preamble, id1, body1, id2, body2, ...]
    written = 0
    bodies = list(zip(sections[1::2], sections[2::2], strict=False))
    for scenario_id, body in bodies:
        klass = _CLASS_BY_ID.get(scenario_id, "unknown")
        users = _USER_RE.findall(body)
        answers = _ASST_RE.findall(body)
        for index, (ask, answer) in enumerate(zip(users, answers, strict=False)):
            # Shared id across small/mid so COMPARE.md can pair by case_id.
            case_id = f"{scenario_id}-t{index + 1}-{written:03d}"
            payload = {
                "case_id": case_id,
                "class": klass,
                "scenario_id": scenario_id,
                "ask": ask.strip(),
                "answer": answer.strip(),
                "tier": tier,
            }
            (dest / f"{case_id}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            written += 1
    return written


def _measure_latency(*, tier: str, run_dir: Path, metrics_out: Path) -> None:
    cmd = [
        sys.executable,
        str(_ROOT / "scripts" / "measure_writer_tier_latency.py"),
        "--log",
        str(run_dir / "logs.jsonl"),
        "--turns",
        str(run_dir / "turns.jsonl"),
        "--provenance",
        str(run_dir / "provenance.json"),
        "--tier",
        tier,
        "--out",
        str(metrics_out),
    ]
    subprocess.run(cmd, cwd=_ROOT, check=True)  # noqa: S603 — fixed argv, no shell


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=_ROOT / "env" / ".env")
    parser.add_argument("--out-root", type=Path, default=_DEFAULT_OUT)
    parser.add_argument("--repeat", type=int, default=25, help="repeats per scenario (≥25 → ≥50 social turns)")
    parser.add_argument("--warmup", action="store_true", default=True)
    parser.add_argument("--no-warmup", action="store_true")
    args = parser.parse_args(argv)
    warmup = False if args.no_warmup else args.warmup
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    root = args.out_root / stamp
    quality_small = root / "quality" / "small"
    quality_mid = root / "quality" / "mid"

    for tier in ("small", "mid"):
        started = datetime.now(UTC)
        run_dir = root / tier
        _run_tier(
            tier=tier,
            out_dir=run_dir,
            env_file=args.env_file,
            repeat=args.repeat,
            warmup=warmup,
        )
        finished = datetime.now(UTC)
        _write_provenance(out_dir=run_dir, tier=tier, started=started, finished=finished, repeat=args.repeat)
        dialogue = run_dir / "dialogue.md"
        if dialogue.is_file():
            n = _extract_quality_cases(
                dialogue,
                tier=tier,
                dest=quality_small if tier == "small" else quality_mid,
            )
            print(f"quality cases tier={tier}: {n}")
        _measure_latency(tier=tier, run_dir=run_dir, metrics_out=run_dir / "metrics.json")

    compare_out = root / "quality" / "COMPARE.md"
    subprocess.run(  # noqa: S603 — fixed argv, no shell
        [
            sys.executable,
            str(_ROOT / "scripts" / "compare_writer_tier_quality.py"),
            "--small-dir",
            str(quality_small),
            "--mid-dir",
            str(quality_mid),
            "--out",
            str(compare_out),
            "--min-per-class",
            "20",
        ],
        cwd=_ROOT,
        check=False,
    )
    print(f"\nbattery complete: {root}")
    print(f"COMPARE: {compare_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
