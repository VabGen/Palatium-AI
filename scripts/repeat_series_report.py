#!/usr/bin/env python
"""Repeat-series report: how often a live turn repeated itself, without reply text.

Why this exists
---------------
The repeat fuse (``domain/policies/repeat.py``) is measured, not guessed: every answered turn
writes ``answer.writer stage=final`` with ``answer_hash``/``identical_streak``/``same_ask_repeats``,
and every fuse decision writes ``answer.repeat_check`` with ``blocked``. After the rollout this
script turns a log window into the two numbers the owner asked for — how long the verbatim
tail got (``identical_streak``) and how many turns the fuse replaced with an admission — with
no reply text anywhere in the artefact (I4/020).

Nothing is inferred: a record that lacks a field fails the run instead of counting as zero,
and a pre-S2 window (no ``same_ask_repeats``) is reported as such, because the neighbour-only
fuse and the pair fuse are not the same measurement.

Usage
-----
    uv run python scripts/repeat_series_report.py --input logs/app.jsonl
    docker logs palatium-api 2>&1 | uv run python scripts/repeat_series_report.py --input -

Exit code is 1 when the window cannot be measured; the message names the reason.
"""

from __future__ import annotations

import argparse
import json
import sys

from pathlib import Path
from typing import Any, Final

from palatium_ai.application.orchestration.repeat_report import (
    REPEAT_CHECK_EVENT,
    WRITER_EVENT,
    RepeatSeriesError,
    report_lines,
    summarize_repeat_series,
)

#: Events the report consumes; every other line is skipped before JSON is even parsed.
_INTERESTING: Final[frozenset[str]] = frozenset({WRITER_EVENT, REPEAT_CHECK_EVENT})


def _read_records(*, path: Path) -> list[dict[str, Any]]:
    try:
        text = sys.stdin.read() if str(path) == "-" else path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"log {path} is unreadable: {exc}"
        raise RepeatSeriesError(msg) from exc
    records: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if '"event"' not in line:
            continue
        try:
            raw: object = json.loads(line)
        except json.JSONDecodeError as exc:
            msg = f"{path}:{lineno} is not JSON: {exc}"
            raise RepeatSeriesError(msg) from exc
        if not isinstance(raw, dict):
            msg = f"{path}:{lineno} is not a JSON object"
            raise RepeatSeriesError(msg)
        record: dict[str, Any] = raw
        if record.get("event") in _INTERESTING:
            records.append(record)
    if not records:
        msg = f"{path} has no {WRITER_EVENT}/{REPEAT_CHECK_EVENT} events; the window is not measured"
        raise RepeatSeriesError(msg)
    return records


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Report the live repeat series of a log window.")
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="JSONL log file, or - for stdin",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        rows = summarize_repeat_series(_read_records(path=args.input))
    except RepeatSeriesError as exc:
        print(f"repeat-series: {exc}", file=sys.stderr)
        return 1
    for line in report_lines(rows):
        print(line)
    if not rows:
        # Ambiguous on purpose: the records existed but none carried a final writer line.
        print("repeat-series: window has no answered turn (stage=final), nothing to measure", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
