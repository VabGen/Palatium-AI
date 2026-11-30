# src/palatium_ai/application/orchestration/repeat_report.py

"""Repeat-series report (owner S4): the live fuse, measured from the log without reply text.

The measurement already exists — ``answer.writer stage=final`` carries ``answer_hash``,
``identical_streak`` and (since S2) ``same_ask_repeats``, and ``answer.repeat_check`` carries
the fuse's verdict. What was missing is a *reader*: «сколько раз ход застрял» could only be
asserted by replaying a run by hand, and a hand-copied number is not evidence.

Two rules, the same as every other report in this package:

* **A missing field is an error, not a zero** (I7). A log from before S2 has no
  ``same_ask_repeats``; averaging it with a post-S2 window would silently compare two
  different measurements, so the caller is told to split the window.
* **No reply text.** The report joins on ``thread_id`` and counts digests; the sentences the
  user saw never enter the artefact (I4, 020 whitelist).

The script that reads JSONL is ``scripts/repeat_series_report.py``; this module is pure so the
test and the operator compute the same numbers.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

#: The two events the report reads. Everything else in the line is ignored.
WRITER_EVENT: Final[str] = "answer.writer"
REPEAT_CHECK_EVENT: Final[str] = "answer.repeat_check"

#: Only the final writer line carries a measurement; the decision line is written before the
#: answer exists and has no digest.
FINAL_STAGE: Final[str] = "final"


class RepeatSeriesError(RuntimeError):
    """The report cannot be produced, and the reason is named."""


class RepeatSeriesRow(BaseModel):
    """One thread's measured repeat series."""

    model_config = ConfigDict(frozen=True)

    thread_id: str = Field(min_length=1)
    #: ``answer.writer stage=final`` lines seen for this thread (one per answered turn).
    answers: int = Field(ge=0)
    #: Answers whose ``identical_streak > 1``: the verbatim-tail series.
    repeated: int = Field(ge=0)
    #: Longest verbatim tail observed (1 = no repeats at all).
    longest_streak: int = Field(ge=1)
    #: Answers whose pair (ask, answer) already happened in the window — the S2 number. It is
    #: ``>= repeated`` by construction, so a gap between the two columns is the oscillation
    #: the old neighbour-only fuse could not see.
    stuck: int = Field(ge=0)
    #: ``answer.repeat_check blocked=True``: how many turns the fuse replaced with an admission.
    admissions: int = Field(ge=0)


def _text(record: Mapping[str, object], field: str, *, where: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        msg = f"{where}: {field} must be a non-empty string, got {value!r}"
        raise RepeatSeriesError(msg)
    return value.strip()


def _count(record: Mapping[str, object], field: str, *, where: str, minimum: int = 0) -> int:
    value = record.get(field)
    # ``bool`` is an ``int`` in Python; a boolean in a count column is a wrong event, not a 1.
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        msg = f"{where}: {field} must be an integer >= {minimum}, got {value!r}"
        raise RepeatSeriesError(msg)
    return value


def summarize_repeat_series(records: Iterable[Mapping[str, object]]) -> tuple[RepeatSeriesRow, ...]:
    """Fold log records (in order) into one row per thread; threads keep first-seen order."""
    answers: dict[str, int] = {}
    repeated: dict[str, int] = {}
    longest: dict[str, int] = {}
    stuck: dict[str, int] = {}
    admissions: dict[str, int] = {}

    for index, record in enumerate(records, start=1):
        event = record.get("event")
        if event == WRITER_EVENT:
            stage = record.get("stage")
            if stage != FINAL_STAGE:
                continue
            where = f"record {index} ({WRITER_EVENT})"
            thread_id = _text(record, "thread_id", where=where)
            streak = _count(record, "identical_streak", where=where, minimum=1)
            pairs = _count(record, "same_ask_repeats", where=where)
            answers[thread_id] = answers.get(thread_id, 0) + 1
            repeated[thread_id] = repeated.get(thread_id, 0) + (1 if streak > 1 else 0)
            stuck[thread_id] = stuck.get(thread_id, 0) + (1 if pairs > 0 else 0)
            longest[thread_id] = max(longest.get(thread_id, 1), streak)
        elif event == REPEAT_CHECK_EVENT:
            where = f"record {index} ({REPEAT_CHECK_EVENT})"
            blocked = record.get("blocked")
            if isinstance(blocked, bool) and blocked:
                thread_id = _text(record, "thread_id", where=where)
                admissions[thread_id] = admissions.get(thread_id, 0) + 1

    return tuple(
        RepeatSeriesRow(
            thread_id=thread_id,
            answers=answers[thread_id],
            repeated=repeated.get(thread_id, 0),
            longest_streak=longest.get(thread_id, 1),
            stuck=stuck.get(thread_id, 0),
            admissions=admissions.get(thread_id, 0),
        )
        for thread_id in answers
    )


def report_lines(rows: tuple[RepeatSeriesRow, ...]) -> list[str]:
    """A fixed-width table plus the totals — readable in a terminal and greppable in CI."""
    if not rows:
        return ["repeat-series: no_data — no answer.writer stage=final events in the window"]
    header = f"{'thread':<24} {'answers':>7} {'repeated':>8} {'longest':>7} {'stuck':>6} {'admissions':>10}"
    lines = [header, "-" * len(header)]
    lines.extend(
        f"{row.thread_id[:24]:<24} {row.answers:>7} {row.repeated:>8} {row.longest_streak:>7} {row.stuck:>6} {row.admissions:>10}"
        for row in rows
    )
    total_answers = sum(row.answers for row in rows)
    lines.append(
        f"{'TOTAL':<24} {total_answers:>7} {sum(row.repeated for row in rows):>8} "
        f"{max(row.longest_streak for row in rows):>7} {sum(row.stuck for row in rows):>6} "
        f"{sum(row.admissions for row in rows):>10}"
    )
    return lines


__all__ = [
    "FINAL_STAGE",
    "REPEAT_CHECK_EVENT",
    "WRITER_EVENT",
    "RepeatSeriesError",
    "RepeatSeriesRow",
    "report_lines",
    "summarize_repeat_series",
]
