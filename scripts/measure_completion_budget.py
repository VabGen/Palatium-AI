r"""Completion-budget calibration: p95 completion tokens per profile (ADR-0015, I9/I18).

The Formatter ceiling is a measured product decision, not a constant: ``policy.yaml``
carries one ceiling per :data:`CompletionProfile`, and each number is supposed to be
``p95(completion_tokens | profile) * p95_multiplier``. This script produces that table
from the ``formatter.completion`` log lines the Formatter emits (one per generation
attempt, with ``completion_profile``, ``completion_tokens``, ``finish_reason``,
``truncated``).

Both capture shapes are read: structlog's **console** renderer (what the container
actually prints) and JSONL. The parser is not re-implemented here — it is the same
``audit_harness.parse_line`` the rest of the tooling uses, because an instrument that
only understands one of the two shapes reports ``n=0`` for a log full of samples, and
a table of zeros reads like "nothing was measured" instead of "the reader is blind".

Usage::

    # p95 table from a captured log file (structlog JSON, one object per line)
    uv run python scripts/measure_completion_budget.py --log ops/live.jsonl

    # CI/hand gate: non-zero exit when a shipped ceiling truncates the measured p95
    uv run python scripts/measure_completion_budget.py --log ops/live.jsonl --check

    # machine-readable, for the SLO report
    uv run python scripts/measure_completion_budget.py --log ops/live.jsonl --json

Reads stdin when ``--log`` is omitted, so ``docker compose logs formatter | ...`` works.
Nothing is written back: a ceiling edit stays a reviewed change to ``policy.yaml``
(re-running ``--check`` afterwards is the verification).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, cast

from palatium_ai.application.orchestration import policy
from palatium_ai.domain.policies.types import COMPLETION_PROFILES, CompletionProfile

#: Event name emitted once per generation attempt (``formatter/agent.py``).
COMPLETION_EVENT = "formatter.completion"
#: Below this many samples a profile's p95 is noise, not a measurement: it is printed
#: but never used to fail ``--check``.
DEFAULT_MIN_SAMPLES = 30


@dataclass
class ProfileSamples:
    tokens: list[int] = field(default_factory=list)
    latency_ms: list[float] = field(default_factory=list)
    truncated: int = 0

    def add(self, record: Mapping[str, Any]) -> None:
        tokens = _as_int(record.get("completion_tokens"))
        if tokens is not None:
            self.tokens.append(tokens)
        latency = _as_float(record.get("duration_ms"))
        if latency is not None:
            self.latency_ms.append(latency)
        if record.get("truncated") is True:
            self.truncated += 1


def p95(values: Iterable[float]) -> float | None:
    """Nearest-rank 95th percentile; ``None`` for no samples (never a fake zero)."""
    ordered = sorted(values)
    if not ordered:
        return None
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def iter_records(lines: Iterable[str]) -> Iterator[Mapping[str, Any]]:
    """Every parsed log event as a flat mapping — console and JSONL share one parser.

    The parser is ``scripts/audit_harness.py`` (the tool that decides whether *other*
    instruments lie); importing it instead of re-deriving the ``key=value`` split keeps
    this table and the audit's tables reading the same physical line the same way.
    """
    events, _ = _log_parser().parse_log(list(lines))
    for event in events:
        yield {"event": event.name, **event.fields}


class _ParsedEvent(Protocol):
    name: str
    fields: dict[str, object]


class _LogParser(Protocol):
    def parse_log(self, lines: list[str]) -> tuple[list[_ParsedEvent], int]: ...


def _log_parser() -> _LogParser:
    """Load the shared log parser by path: ``scripts/`` is not an importable package."""
    path = Path(__file__).resolve().parent / "audit_harness.py"
    spec = importlib.util.spec_from_file_location("palatium_audit_harness", path)
    if spec is None or spec.loader is None:  # pragma: no cover - a missing script is a broken checkout
        raise RuntimeError(f"shared log parser not found: {path}")
    module: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast("_LogParser", module)


def collect(records: Iterable[Mapping[str, Any]]) -> dict[CompletionProfile, ProfileSamples]:
    """Group ``formatter.completion`` records by profile; other events are ignored."""
    samples: dict[CompletionProfile, ProfileSamples] = {}
    by_name: dict[str, CompletionProfile] = {name: name for name in COMPLETION_PROFILES}
    for record in records:
        if _event(record) != COMPLETION_EVENT:
            continue
        key = by_name.get(str(record.get("completion_profile") or "").strip())
        if key is None:
            continue
        samples.setdefault(key, ProfileSamples()).add(record)
    return samples


def proposed_ceiling(sample: ProfileSamples, *, multiplier: float) -> int | None:
    """``p95 * multiplier`` rounded up — the number the measurement says to ship."""
    measured = p95(sample.tokens)
    if measured is None:
        return None
    return math.ceil(measured * multiplier)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    shipped = policy.shipped_policy().completion_budget
    samples = collect(iter_records(_read(args.log)))
    rows = _rows(samples, shipped=shipped, args=args)

    if args.json:
        print(json.dumps({"profiles": rows, "latency_reference_ms": shipped.latency_reference_ms}, ensure_ascii=False, indent=2))
    else:
        _print_table(rows, shipped=shipped, multiplier=shipped.p95_multiplier, min_samples=args.min_samples)

    if not args.check:
        return 0
    return _check(rows, shipped=shipped, args=args)


def _rows(
    samples: Mapping[CompletionProfile, ProfileSamples],
    *,
    shipped: policy.CompletionBudgetPolicy,
    args: argparse.Namespace,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for profile in COMPLETION_PROFILES:
        sample = samples.get(profile, ProfileSamples())
        rows.append(
            {
                "profile": profile,
                "samples": len(sample.tokens),
                "p95_tokens": p95(sample.tokens),
                "proposed": proposed_ceiling(sample, multiplier=shipped.p95_multiplier),
                "shipped": shipped.profiles[profile].max_completion_tokens,
                "truncated": sample.truncated,
                "p95_latency_ms": p95(sample.latency_ms),
            }
        )
    return rows


def _check(
    rows: list[dict[str, Any]],
    *,
    shipped: policy.CompletionBudgetPolicy,
    args: argparse.Namespace,
) -> int:
    problems: list[str] = []
    for row in rows:
        if row["samples"] < args.min_samples or row["proposed"] is None:
            continue
        if row["proposed"] > row["shipped"]:
            problems.append(
                f"{row['profile']}: shipped {row['shipped']} < proposed {row['proposed']} "
                f"(p95={row['p95_tokens']}, n={row['samples']}) — the ceiling truncates real answers"
            )
        latency = row["p95_latency_ms"]
        if latency is not None and latency > shipped.latency_reference_ms:
            problems.append(f"{row['profile']}: p95 latency {latency:.0f} ms > {shipped.latency_reference_ms} ms")
    if problems:
        print()
        for problem in problems:
            print(f"FAIL {problem}")
        return 1
    print("\nOK: every measured profile fits its shipped ceiling and the latency reference.")
    return 0


def _print_table(
    rows: list[dict[str, Any]],
    *,
    shipped: policy.CompletionBudgetPolicy,
    multiplier: float,
    min_samples: int,
) -> None:
    print(f"completion budget calibration — measured_at={shipped.measured_at} p95_multiplier={multiplier}")
    print(f"latency_reference_ms={shipped.latency_reference_ms} min_samples={min_samples}")
    print()
    header = f"{'profile':<22}{'n':>6}{'p95_tok':>9}{'proposed':>10}{'shipped':>9}{'trunc':>7}{'p95_ms':>9}"
    print(header)
    print("-" * len(header))
    for row in rows:
        print(
            f"{row['profile']:<22}{row['samples']:>6}"
            f"{_fmt(row['p95_tokens']):>9}{_fmt(row['proposed']):>10}{row['shipped']:>9}"
            f"{row['truncated']:>7}{_fmt(row['p95_latency_ms']):>9}"
        )
    missing = [row["profile"] for row in rows if row["samples"] < min_samples]
    if missing:
        print()
        print(f"insufficient samples (<{min_samples}), p95 is indicative only: {', '.join(missing)}")


def _read(paths: list[str]) -> Iterator[str]:
    if not paths:
        yield from sys.stdin
        return
    for raw in paths:
        with Path(raw).open(encoding="utf-8") as handle:
            yield from handle


def _event(record: Mapping[str, Any]) -> str:
    for key in ("event", "event_name", "message"):
        value = record.get(key)
        if isinstance(value, str):
            return value
    return ""


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return None
    return None


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _fmt(value: float | int | None) -> str:
    return "-" if value is None else f"{value:.0f}" if isinstance(value, float) else str(value)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="p95 completion-token table per Formatter profile.")
    parser.add_argument(
        "--log",
        nargs="*",
        default=[],
        help="log files (structlog console or JSONL; default: stdin)",
    )
    parser.add_argument("--check", action="store_true", help="exit 1 when a shipped ceiling truncates p95")
    parser.add_argument("--json", action="store_true", help="print the table as JSON")
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
