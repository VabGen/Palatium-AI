"""D10 calibration must refuse a capture it cannot trust, and must see its own event.

Two defects are pinned here, both already paid for elsewhere in this repo:

* **Blind instrument.** ``turn_rows`` keep only ``hop_slowest_*`` — one node per turn — so a
  per-node p95 cannot be recovered from them. Reading that file would print ``n=0`` for a log
  full of samples, the same way the completion-budget tool reported zeros against a console
  capture. The sample source is ``agent.turn.hops``; these tests feed it and assert the numbers.
* **Right number, wrong conditions.** After D10-ка the gateway's response cache is known to
  answer in ~100 ms, so a latency table taken through it measures the cache. A capture without
  a proven cache bypass is not a measurement: the tool exits non-zero instead of printing a
  table someone would paste into ``policy.yaml``.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_intent_latency.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_intent_latency_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load()


def _hops(classifier: float, writer: float, *, turns: int = 40) -> list[dict[str, Any]]:
    return [
        {
            "event": "agent.turn.hops",
            "hop_ms": {"intent_classifier": classifier, "formatter": writer},
        }
        for _ in range(turns)
    ]


def _series(tmp_path: Path, *, bypass: str | None = "extra_body={'cache': {'no-cache': True}}") -> Path:
    directory = tmp_path / "nc-t00-turn2"
    directory.mkdir()
    (directory / "logs.jsonl").write_text(
        "\n".join(json.dumps(record) for record in _hops(1200.0, 240.0)) + "\n", encoding="utf-8"
    )
    meta: dict[str, Any] = {"run_window": {"finished_at_utc": "2026-11-26T14:14:58+00:00"}}
    if bypass is not None:
        meta["cache_bypass"] = bypass
    (directory / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return directory


def test_per_node_samples_come_from_the_hop_map_not_from_the_slowest_node(tool: ModuleType) -> None:
    """Both nodes are counted on every turn: ``hop_slowest`` would only ever name one."""
    samples = tool.collect(_hops(1200.0, 240.0, turns=3))

    assert samples.turns == 3
    assert samples.node("intent_classifier") == [1200.0, 1200.0, 1200.0]
    assert samples.node("formatter") == [240.0, 240.0, 240.0]


def test_a_record_without_a_hop_map_is_counted_apart_and_never_as_zero(tool: ModuleType) -> None:
    """A blind line is "not measured", not "0 ms" — a zero would drag the p95 down."""
    records = [*_hops(1200.0, 240.0, turns=2), {"event": "agent.turn.hops", "hop_slowest_ms": 900}]

    samples = tool.collect(records)

    assert samples.turns == 2
    assert samples.without_map == 1
    assert samples.node("intent_classifier") == [1200.0, 1200.0]


def test_the_model_is_read_from_the_route_event_that_actually_sent_it(tool: ModuleType) -> None:
    """The block is bound to the model the tier resolved to; the capture is the evidence."""
    records = [*_hops(10.0, 5.0, turns=2), {"event": "harness.llm_call", "model": "tier-small"}]

    samples = tool.collect(records)

    assert samples.models == {"tier-small": 1}


def test_a_warmup_turn_is_counted_apart_and_never_in_a_percentile(tool: ModuleType) -> None:
    """``--warmup`` turns are discarded by the runner: a cold start must not reach the p95.

    The 2026-11-26 capability series (40 warmup + 40 measured) reported ``formatter``
    p95 = 271 ms only because 40 greeting warmups, a different prompt, were mixed in.
    """
    warm = {
        "event": "agent.turn.hops",
        "thread_id": "scenario-capability-what-can-you-do-20261126T181445Z-warmup",
        "hop_ms": {"intent_classifier": 5003.0, "formatter": 2640.0},
    }
    records = [*_hops(1200.0, 240.0, turns=2), warm]

    samples = tool.collect(records)

    assert samples.warmup == 1
    assert samples.turns == 2
    assert samples.node("intent_classifier") == [1200.0, 1200.0]
    assert samples.node("formatter") == [240.0, 240.0]


def test_a_projection_that_fits_says_retried(tool: ModuleType) -> None:
    """Tiny hops inside 2000 ms: the shipped policy allows the retry."""
    row = tool.projection(tool.collect(_hops(10.0, 5.0)), min_samples=30, bound_ms=2000, measured_on="2026-11-26", label="row")

    assert row["fits"] is True
    assert row["projected"]["p50"]["outcome"] == "retried"
    assert row["projected"]["p50"]["projected_ms"] == 25


def test_a_projection_that_does_not_fit_says_not_retryable(tool: ModuleType) -> None:
    """The classifier's own p95 already burns the bound: no second call is spent."""
    row = tool.projection(
        tool.collect(_hops(1200.0, 240.0)), min_samples=30, bound_ms=2000, measured_on="2026-11-26", label="row"
    )

    assert row["fits"] is False
    assert row["projected"]["p95"]["outcome"] == "not_retryable"
    assert row["projected"]["p95"]["projected_ms"] == 1200 + 1200 + 240


def test_a_thin_sample_is_reported_instead_of_projected(tool: ModuleType) -> None:
    """``min_samples`` is not a formality: five turns do not decide a p95."""
    row = tool.projection(
        tool.collect(_hops(10.0, 5.0, turns=5)), min_samples=30, bound_ms=2000, measured_on="2026-11-26", label="row"
    )

    assert row["fits"] is None
    assert row["why"] == "insufficient_samples"


def test_a_cached_capture_is_refused(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """No proven bypass → no table: the numbers would describe the cache (D10-ка)."""
    directory = _series(tmp_path, bypass=None)

    assert tool.main(["--series", str(directory)]) == 2
    assert "no cache bypass" in capsys.readouterr().out


def test_a_published_gateway_cache_note_counts_as_bypass(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """``gateway_cache: bypassed per request`` is the shape ``provenance.json`` ships."""
    directory = _series(tmp_path, bypass="bypassed per request; RESPONSE_CACHE_ENABLED=false")

    assert tool.main(["--series", str(directory), "--json"]) == 0
    assert "FAIL" not in capsys.readouterr().out


def test_a_capture_that_says_it_kept_the_cache_is_refused(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """«NOT bypassed» contains «bypass»: a substring gate would accept a cached series.

    Found 2026-11-26 while ``run_scenarios.py`` started writing ``run_meta.json``: the
    negative branch writes exactly such a string, and the measurement accepted it.
    """
    for note in (
        "NOT bypassed: this capture cannot calibrate a latency series",
        "gateway cache kept (bypass not applied)",
        "no bypass armed for this run",
    ):
        directory = tmp_path / f"kept-{abs(hash(note))}"
        directory.mkdir()
        (directory / "logs.jsonl").write_text(
            "\n".join(json.dumps(record) for record in _hops(1200.0, 240.0)) + "\n", encoding="utf-8"
        )
        (directory / "run_meta.json").write_text(json.dumps({"cache_bypass": "", "gateway_cache": note}), encoding="utf-8")

        assert tool.main(["--series", str(directory)]) == 2, note
        assert "no cache bypass" in capsys.readouterr().out


def test_a_published_provenance_copy_is_used_when_the_series_has_none(tool: ModuleType, tmp_path: Path) -> None:
    """``nc-*-first`` series carry no run_meta: the results copy is the published provenance."""
    directory = tmp_path / "artifacts" / "nc-t04-first"
    directory.mkdir(parents=True)
    (directory / "logs.jsonl").write_text(
        "\n".join(json.dumps(record) for record in _hops(1200.0, 240.0)) + "\n", encoding="utf-8"
    )
    published = tmp_path / "published" / "nc-t04-first"
    published.mkdir(parents=True)
    (published / "provenance.json").write_text(json.dumps({"cache_bypass": "no-cache"}), encoding="utf-8")

    assert tool.main(["--series", str(directory), "--provenance-root", str(tmp_path / "published"), "--json"]) == 0


def test_the_json_report_carries_the_numbers_and_the_verdict(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """End-to-end: the table must carry samples, not zeros, plus the row verdicts."""
    directory = _series(tmp_path)

    assert tool.main(["--series", str(directory), "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    nodes = {row["node"]: row for row in report["nodes"]}
    assert nodes["intent_classifier"]["samples"] == 40
    assert nodes["intent_classifier"]["p95_ms"] == 1200.0
    assert nodes["formatter"]["p95_ms"] == 240.0
    assert report["models"] == {}
    assert report["measured_at"] == "2026-11-26"
    assert report["runtime_bound"]["bound_ms"] > 0
    assert {row["label"] for row in report["rows"]} >= {"social_conversation", "capability_discovery"}


def test_a_raw_log_needs_its_provenance(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """An unproven capture is refused before a single line is parsed."""
    log = tmp_path / "live.jsonl"
    log.write_text(json.dumps(_hops(10.0, 5.0, turns=1)[0]) + "\n", encoding="utf-8")

    assert tool.main(["--log", str(log)]) == 2
    assert "--provenance" in capsys.readouterr().out


def _forced_series(tmp_path: Path, *, note: str = "forced below the Critic gate") -> Path:
    directory = _series(tmp_path)
    meta = {"cache_bypass": "no-cache", "judged_turn": note, "run_window": {"finished_at_utc": "2026-11-26T19:30:40+00:00"}}
    (directory / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return directory


def test_a_forced_judged_capture_is_refused_as_a_retry_calibration(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """A manufactured route is not the shipped turn's distribution.

    The forced series (2026-11-26) had a capability writer at p95 1832 ms where the narrow
    rows' floor is 350 — calibrating ``intent_retry`` from it would block a retry the shipped
    turn can afford, i.e. the same «right number, wrong conditions» defect as the cache (D10-ка).
    """
    directory = _forced_series(tmp_path)

    assert tool.main(["--series", str(directory)]) == 2
    out = capsys.readouterr().out
    assert "forced the judged route" in out
    assert "--judged" in out


def test_a_forced_capture_with_the_flag_reports_nodes_and_no_projection(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """The judged p95 is real evidence for the node table — and only for the node table."""
    directory = _forced_series(tmp_path)

    assert tool.main(["--series", str(directory), "--judged", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["forced_capture"] is True
    assert report["nodes"], "the per-node numbers must still be reported"
    assert report["rows"] == [], "no row verdict may be derived from a forced route"
    assert report["runtime_bound"]["why"] == "forced_capture"


def test_a_natural_capture_is_never_labelled_forced(tool: ModuleType, tmp_path: Path, capsys: Any) -> None:
    """The marker is the artifact's claim, not an assumption of the tool."""
    assert tool.main(["--series", str(_series(tmp_path)), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["forced_capture"] is False
    assert report["rows"], "a natural capture still projects the retry"
