"""The completion-budget calibration must read the log the product actually writes.

F1 (formatter stopped at ``finish_reason=length``, 1 of 3) was declared "uncalibratable"
because the tool that is supposed to measure ``p95(completion_tokens)`` reported
``n=0`` for every profile against a live capture — while that capture contained three
real ``formatter.completion`` events. The cause was not the absence of samples: the
parser accepted only JSON lines, and the production capture is structlog's *console*
renderer. An instrument that cannot see its own event is the same defect class as
"the embeddings instrument was invisible to the audit".

These tests pin both formats, the flat-field precedence over the nested ``payload``
dump, and the end-to-end ``--json`` output, because a table of zeros looks exactly
like "nothing was measured".
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_completion_budget.py"

#: Verbatim console-rendered lines from ``artifacts/live-api-20261121.log`` (the capture
#: that produced F1). Shortening them would remove the ``payload={...}`` duplicate that
#: these tests use to prove which copy of a field is authoritative.
CONSOLE_LINES: list[str] = [
    "2026-11-21T16:37:11.269091+00:00 [info     ] formatter.completion           "
    "completion_profile=default completion_tokens=632 content_chars=2066 filename=agent.py "
    "finish_reason=stop func_name=_log_formatter_completion lineno=122 max_tokens=1024 "
    "outcome=valid payload={'task_id': '674ff754-b55c-42ae-8c5b-57a01699b09b', "
    "'completion_profile': 'default', 'max_tokens': 1024, 'finish_reason': 'stop', "
    "'completion_tokens': 632, 'content_chars': 2066, 'outcome': 'valid', 'truncated': False, "
    "'filename': 'agent.py', 'func_name': '_log_formatter_completion', 'lineno': 122, "
    "'user_id': 'live-owner-124d4b45', 'session_id': 'live-owner-95cb48a9'} "
    "run_id=674ff754-b55c-42ae-8c5b-57a01699b09b session_id=live-owner-95cb48a9 "
    "task_id=674ff754-b55c-42ae-8c5b-57a01699b09b trace_id=140529fa20fb4917ad40674146cd8f8f "
    "truncated=False ts=2026-11-21T16:37:11.269091+00:00 turn_id=674ff754-b55c-42ae-8c5b-57a01699b09b "
    "user_id=live-owner-124d4b45",
    "2026-11-21T16:37:51.001097+00:00 [warning  ] formatter.completion           "
    "completion_profile=analysis completion_tokens=1654 content_chars=5194 filename=agent.py "
    "finish_reason=length func_name=_log_formatter_completion lineno=120 max_tokens=1654 "
    "outcome=incomplete payload={'task_id': '0dc00959-20d0-4435-9afb-cb6b0c76950d', "
    "'completion_profile': 'analysis', 'max_tokens': 1654, 'finish_reason': 'length', "
    "'completion_tokens': 1654, 'content_chars': 5194, 'outcome': 'incomplete', "
    "'truncated': True, 'filename': 'agent.py', 'func_name': '_log_formatter_completion', "
    "'lineno': 120, 'user_id': 'live-owner-124d4b45', 'session_id': 'live-owner-95cb48a9'} "
    "run_id=0dc00959-20d0-4435-9afb-cb6b0c76950d session_id=live-owner-95cb48a9 "
    "task_id=0dc00959-20d0-4435-9afb-cb6b0c76950d trace_id=19da51de412440bd9554656cc0d09d3b "
    "truncated=True ts=2026-11-21T16:37:51.001097+00:00 turn_id=0dc00959-20d0-4435-9afb-cb6b0c76950d "
    "user_id=live-owner-124d4b45",
    "2026-11-21T16:38:01.047314+00:00 [info     ] formatter.completion           "
    "completion_profile=analysis completion_tokens=1637 content_chars=5121 filename=agent.py "
    "finish_reason=stop func_name=_log_formatter_completion lineno=122 max_tokens=3308 "
    "outcome=repaired payload={'task_id': '0dc00959-20d0-4435-9afb-cb6b0c76950d', "
    "'completion_profile': 'analysis', 'max_tokens': 3308, 'finish_reason': 'stop', "
    "'completion_tokens': 1637, 'content_chars': 5121, 'outcome': 'repaired', "
    "'truncated': False, 'filename': 'agent.py', 'func_name': '_log_formatter_completion', "
    "'lineno': 122, 'user_id': 'live-owner-124d4b45', 'session_id': 'live-owner-95cb48a9'} "
    "run_id=0dc00959-20d0-4435-9afb-cb6b0c76950d session_id=live-owner-95cb48a9 "
    "task_id=0dc00959-20d0-4435-9afb-cb6b0c76950d trace_id=19da51de412440bd9554656cc0d09d3b "
    "truncated=False ts=2026-11-21T16:38:01.047314+00:00 turn_id=0dc00959-20d0-4435-9afb-cb6b0c76950d "
    "user_id=live-owner-124d4b45",
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_completion_budget_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load()


def test_a_console_capture_is_read_at_all(tool: ModuleType) -> None:
    """The live capture is console-rendered: the tool reported n=0 for every profile."""
    samples = tool.collect(tool.iter_records(CONSOLE_LINES))

    assert set(samples) == {"default", "analysis"}
    assert samples["default"].tokens == [632]
    assert samples["analysis"].tokens == [1654, 1637]


def test_a_length_stop_is_counted_as_truncated_and_a_repair_is_not(tool: ModuleType) -> None:
    """``truncated`` is a typed fact per attempt: the repaired answer is not a truncation."""
    samples = tool.collect(tool.iter_records(CONSOLE_LINES))

    assert samples["analysis"].truncated == 1
    assert samples["default"].truncated == 0


def test_the_flat_field_wins_over_the_payload_dump(tool: ModuleType) -> None:
    """``payload={...}`` repeats the fields; a later edit must not read the nested copy."""
    line = (
        "2026-11-21T16:37:11.269091+00:00 [info     ] formatter.completion           "
        "completion_profile=prose completion_tokens=42 truncated=False "
        "payload={'completion_tokens': 999999, 'truncated': True} "
        "truncated=False ts=2026-11-21T16:37:11.269091+00:00"
    )

    samples = tool.collect(tool.iter_records([line]))

    assert samples["prose"].tokens == [42]
    assert samples["prose"].truncated == 0


def test_json_lines_keep_working(tool: ModuleType) -> None:
    """A JSONL capture (docker ``--log`` piping) is still a supported input."""
    record = {
        "event": "formatter.completion",
        "completion_profile": "prose",
        "completion_tokens": 100,
        "duration_ms": 1234.5,
        "truncated": False,
        "timestamp": "2026-11-21T16:37:11.269091+00:00",
    }

    samples = tool.collect(tool.iter_records([json.dumps(record)]))

    assert samples["prose"].tokens == [100]
    assert samples["prose"].latency_ms == [1234.5]


def test_latency_is_measured_when_the_event_carries_it(tool: ModuleType) -> None:
    """The latency gate fires only if ``duration_ms`` reaches the table."""
    line = (
        "2026-11-21T16:37:11.269091+00:00 [info     ] formatter.completion           "
        "completion_profile=analysis completion_tokens=200 duration_ms=31000 truncated=False"
    )

    samples = tool.collect(tool.iter_records([line]))

    assert samples["analysis"].latency_ms == [31000.0]


def test_noise_lines_are_skipped_not_fatal(tool: ModuleType) -> None:
    """Access logs and startup text are not calibration samples."""
    lines = [
        'INFO:     127.0.0.1:52000 - "GET /health HTTP/1.1" 200 OK',
        "",
        "Application startup complete.",
        *CONSOLE_LINES,
    ]

    samples = tool.collect(tool.iter_records(lines))

    assert sum(len(sample.tokens) for sample in samples.values()) == 3


def test_the_cli_reports_the_capture_instead_of_zero(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """End-to-end: the JSON table must carry the samples, not ``n=0``."""
    log = tmp_path / "live.log"
    log.write_text("\n".join(CONSOLE_LINES) + "\n", encoding="utf-8")

    assert tool.main(["--log", str(log), "--json"]) == 0

    table = json.loads(capsys.readouterr().out)
    rows = {row["profile"]: row for row in table["profiles"]}
    assert rows["analysis"]["samples"] == 2
    assert rows["analysis"]["p95_tokens"] == 1654
    assert rows["analysis"]["truncated"] == 1
    assert rows["default"]["samples"] == 1


def test_an_exhaustive_capture_still_fails_the_ceiling_check(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """``--check`` keeps its teeth: 30+ samples above a ceiling must exit non-zero."""
    line = (
        "2026-11-21T16:37:11.269091+00:00 [warning  ] formatter.completion           "
        "completion_profile=prose completion_tokens=900 truncated=True"
    )
    log = tmp_path / "live.log"
    log.write_text("\n".join([line] * 40) + "\n", encoding="utf-8")

    assert tool.main(["--log", str(log), "--check"]) == 1
    assert "FAIL" in capsys.readouterr().out
