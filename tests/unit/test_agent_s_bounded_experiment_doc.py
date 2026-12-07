# tests/unit/test_agent_s_bounded_experiment_doc.py

"""Guard for ``docs/agent_s_bounded_experiment.md`` — the in-git copy of the S1 loop experiment.

Why this test: the four arms of the bounded-tool-selection experiment live in
``artifacts/agent_s/*_x5.json`` (gitignored), so the only reviewable record is the doc. The doc
claims a GREEN share, a per-turn token cost and a partition of loop stops; each of those is
arithmetic a reviewer cannot re-derive after the raw runs are gone. This test recomputes them
from the doc itself and fails on drift.

The test never reads ``artifacts/**``: the files are not in git. It catches a doc that contradicts
its own numbers, not a swapped artifact.
"""

from __future__ import annotations

import json
import re

from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_DOC = _REPO / "docs" / "agent_s_bounded_experiment.md"
_METRICS = _REPO / "docs" / "agent_s_bounded_experiment.metrics.json"

#: Column order of the §2 table — frozen so a silent re-order cannot pass review.
_ARMS = (
    "dev baseline",
    "dev bounded",
    "dev bounded-exp",
    "test baseline",
    "test bounded",
    "test bounded-exp",
)

_HASH = re.compile(r"\b[0-9a-f]{64}\b")
_SHARE = re.compile(r"(\d+) / (\d+) = (\d+),(\d+) %")
_DECIMAL = re.compile(r"^(\d+),(\d+)$")

#: The four arms that actually run the loop (baseline has no loop at all).
_LOOP_ARMS = ("dev bounded", "dev bounded-exp", "test bounded", "test bounded-exp")

#: First column of every table this test parses.
_MAIN_HEADER = "Метрика"
_TOTALS_HEADER = "Плечо"
_STOPS_HEADER = "Причина остановки"
_REJECTIONS_HEADER = "Вердикт валидатора"

#: Loop reasons that are quoted twice: in §4 (partition) and in §2 (goal/budget/needs_user).
_CROSS_CHECKED_REASONS = {
    "goal_satisfied": "остановок goal_satisfied",
    "hop_budget": "остановок hop_budget",
    "needs_user": "остановок needs_user",
}


def _text() -> str:
    return _DOC.read_text(encoding="utf-8")


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_separator(cells: list[str]) -> bool:
    return all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def _tables(text: str) -> list[list[list[str]]]:
    """Consecutive markdown table lines, separators dropped."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            cells = _cells(line)
            if not _is_separator(cells):
                current.append(cells)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _table(text: str, header: str) -> list[list[str]]:
    for table in _tables(text):
        if table and _plain(table[0][0]) == header:
            return table
    raise AssertionError(f"table with header {header!r} is missing from the doc")


def _plain(label: str) -> str:
    return label.replace("`", "").replace("*", "").strip()


def _section(text: str, start: str, end: str) -> str:
    """Slice the doc between two headings; a missing heading is a failed claim, not an empty slice."""
    assert start in text, f"doc lost the heading {start!r}"
    body = text.split(start, 1)[1]
    assert end in body, f"doc lost the heading {end!r} after {start!r}"
    return body.split(end, 1)[0]


def _as_count(cell: str) -> int:
    value = _plain(cell)
    assert value.isdigit(), f"expected an integer cell, got {cell!r}"
    return int(value)


def _as_decimal(cell: str) -> float:
    value = _plain(cell)
    match = _DECIMAL.fullmatch(value)
    assert match is not None, f"expected a N,NN cell, got {cell!r}"
    return float(f"{match[1]}.{match[2]}")


def _main_row(text: str, label: str) -> dict[str, str]:
    table = _table(text, _MAIN_HEADER)
    arms = table[0][1:]
    assert tuple(arms) == _ARMS, f"§2 column order changed: {arms}"
    for row in table[1:]:
        if _plain(row[0]) == label:
            assert len(row) == len(_ARMS) + 1, row
            return dict(zip(_ARMS, row[1:], strict=True))
    raise AssertionError(f"§2 has no row {label!r}")


def _totals(text: str) -> dict[str, dict[str, int]]:
    table = _table(text, _TOTALS_HEADER)
    header = [_plain(cell) for cell in table[0]]
    assert header == ["Плечо", "прогонов", "ходов", "токенов всего"], header
    return {_plain(row[0]): dict(zip(header[1:], (int(cell) for cell in row[1:]), strict=True)) for row in table[1:]}


def _addressed_table(text: str, header: str) -> dict[str, dict[str, str]]:
    table = _table(text, header)
    arms = [_plain(cell) for cell in table[0][1:]]
    assert tuple(arms) == _LOOP_ARMS, f"unexpected arm order in {header!r}: {arms}"
    return {_plain(row[0]): dict(zip(arms, row[1:], strict=True)) for row in table[1:]}


def test_doc_exists_and_names_every_artifact() -> None:
    assert _DOC.is_file(), "docs/agent_s_bounded_experiment.md is the in-git copy of the S1 experiment"
    text = _text()
    for name in (
        "baseline_x5.json",
        "bounded_dev_x5.json",
        "bounded_dev_exp_x5.json",
        "bounded_test_x5.json",
        "bounded_test_exp_x5.json",
    ):
        assert name in text, f"doc does not name {name}"


def test_hashes_are_five_distinct_and_well_formed() -> None:
    section = _section(_text(), "### 6.1.", "### 6.2.")
    hashes = _HASH.findall(section)
    assert len(hashes) == 5, f"expected 5 artifact hashes in §6.1, found {len(hashes)}"
    assert len(set(hashes)) == 5, "two artifacts share a hash — one of them is not what it claims to be"


def test_fingerprint_section_names_script_targets_and_modes() -> None:
    section = _section(_text(), "### 6.2.", "## 7.")
    assert "scripts/code_state_fingerprint.py" in section
    for target in (
        "src/palatium_ai/application",
        "src/palatium_ai/domain",
        "mcp_servers",
        "policy.yaml",
    ):
        assert target in section, f"§6.2 does not name the fingerprinted target {target}"
    assert "--since" in section, "the provable-subset mode is the whole point of §6.2"
    assert "--check" in section, "§6.2 must say how to verify the recorded payload"
    assert "11:16:50" in section, "the cutoff must be the last number-bearing artifact, not a guess"


def test_fingerprint_section_states_the_unproven_verdict() -> None:
    """A doc that quietly claims a stronger guarantee than it has is worse than no fingerprint."""
    section = _section(_text(), "### 6.2.", "## 7.")
    assert "состояние не доказано" in section, "the measurement-time state is not reconstructible"
    for tree in ("application", "domain", "mcp_servers", "policy_yaml"):
        assert tree in section or tree.replace("_", ".") in section
    unresolved = re.findall(r"(src/palatium_ai/\S+\.py|src/palatium_ai/\S+\.yaml)\s+1?\d:\d\d:\d\d", section)
    declared = re.search(r"\*\*(\d+)\*\* файл", section)
    assert declared is not None, "§6.2 must state how many files are unresolved, as a number"
    count = int(declared[1])
    assert len(set(unresolved)) == count, f"§6.2 declares {count} files but lists {len(set(unresolved))}"
    assert "18 исключений" in section, "policy.yaml is counted twice in the payload; say so"
    assert "грейдер" in section, "the grader edit must be called out: it moves every number"


def test_fingerprint_section_warns_that_baseline_is_not_the_same_instant() -> None:
    """Baseline was captured at 00:21, the loop at 10:33–10:50: one tree, but not one instant."""
    section = _section(_text(), "### 6.2.", "## 7.")
    assert "00:21" in section
    assert "agent_g_eval.py" in section or "10:01" in section


def test_metrics_json_matches_the_document() -> None:
    """The machine-readable half of §2: a script can diff it, so it must equal the table."""
    payload = json.loads(_METRICS.read_text(encoding="utf-8"))
    arms = payload["arms"]
    text = _text()
    assert set(arms) == set(_ARMS), "metrics.json and §2 disagree on the arm list"
    for arm in _ARMS:
        values = arms[arm]
        green_cell = _plain(_main_row(text, "GREEN")[arm])
        match = _SHARE.fullmatch(green_cell)
        assert match is not None, green_cell
        assert int(match[1]) == values["green"], f"{arm}: frozen GREEN ≠ doc"
        assert int(match[2]) == values["cases"], f"{arm}: frozen cases ≠ doc"
        assert abs(float(f"{match[3]}.{match[4]}") - values["green_share"] * 100) < 0.05, arm
        for label, key in (
            ("missing_tool_chain", "missing_tool_chain"),
            ("missing_cite", "missing_cite"),
            ("вызовов инструментов", "total_calls"),
            ("лишних вызовов (extra_calls)", "extra_calls"),
            ("выдуманных id/значений", "invented_ids"),
            ("записей без HITL", "hitl_violations"),
        ):
            assert _as_count(_main_row(text, label)[arm]) == values[key], f"{arm}: {key} ≠ doc"
        assert abs(_as_decimal(_main_row(text, "токенов/ход")[arm]) - values["tokens_per_turn"]) < 0.005, arm
        for label, key in (
            ("остановок goal_satisfied", "stopped_goal"),
            ("остановок hop_budget", "stopped_budget"),
            ("остановок needs_user", "stopped_needs_user"),
        ):
            assert _as_count(_main_row(text, label)[arm]) == values[key], f"{arm}: {key} ≠ doc"
        totals = _totals(text)[arm]
        assert totals["прогонов"] == values["cases"], f"{arm}: cases ≠ §3"
        assert totals["ходов"] == values["turns"], f"{arm}: turns ≠ §3"
        assert totals["токенов всего"] == values["total_tokens"], f"{arm}: total tokens ≠ §3"


def test_metrics_json_pins_the_artifact_hashes() -> None:
    payload = json.loads(_METRICS.read_text(encoding="utf-8"))
    sources = payload["sources"]
    assert set(sources) == set(_ARMS)
    doc_hashes = set(_HASH.findall(_section(_text(), "### 6.1.", "### 6.2.")))
    for arm, source in sources.items():
        assert source["sha256"] in doc_hashes, f"{arm}: metrics.json cites a hash missing from §6.1"


def test_main_table_has_six_arms_in_fixed_order() -> None:
    table = _table(_text(), _MAIN_HEADER)
    assert tuple(table[0][1:]) == _ARMS


def test_totals_cover_every_arm() -> None:
    totals = _totals(_text())
    assert set(totals) == set(_ARMS)
    for arm, row in totals.items():
        assert row["ходов"] > 0, arm
        assert row["токенов всего"] > 0, arm


def test_every_quoted_share_is_arithmetically_correct() -> None:
    matches = list(_SHARE.finditer(_text()))
    assert matches, "the doc quotes no shares — §2 lost its GREEN row"
    for match in matches:
        numerator, denominator = int(match[1]), int(match[2])
        percent = float(f"{match[3]}.{match[4]}")
        assert denominator > 0, match[0]
        assert abs(numerator / denominator * 100 - percent) < 0.05, match[0]


@pytest.mark.parametrize("arm", _ARMS)
def test_green_shares_match_run_counts(arm: str) -> None:
    text = _text()
    cell = _main_row(text, "GREEN")[arm]
    match = _SHARE.fullmatch(_plain(cell))
    assert match is not None, cell
    assert int(match[2]) == _totals(text)[arm]["прогонов"], f"{arm}: GREEN denominator ≠ runs"


@pytest.mark.parametrize("arm", _ARMS)
def test_tokens_per_turn_matches_totals(arm: str) -> None:
    text = _text()
    totals = _totals(text)[arm]
    quoted = _as_decimal(_main_row(text, "токенов/ход")[arm])
    assert abs(totals["токенов всего"] / totals["ходов"] - quoted) < 0.005, f"{arm}: tokens/turn drifted"


@pytest.mark.parametrize("arm", _LOOP_ARMS)
def test_loop_stop_table_partitions_loop_turns(arm: str) -> None:
    text = _text()
    stops = _addressed_table(text, _STOPS_HEADER)
    loop_turns = _as_count(stops["ходов цикла"][arm])
    reasons = {label: _as_count(row[arm]) for label, row in stops.items() if label != "ходов цикла"}
    assert sum(reasons.values()) == loop_turns, f"{arm}: {reasons} does not add up to {loop_turns}"
    assert reasons["invalid_step"] > 0, f"{arm}: invalid_step vanished — the doc's main finding is gone"


@pytest.mark.parametrize("arm", _LOOP_ARMS)
def test_goal_budget_needs_user_match_stop_table(arm: str) -> None:
    text = _text()
    stops = _addressed_table(text, _STOPS_HEADER)
    for reason, label in _CROSS_CHECKED_REASONS.items():
        assert _as_count(_main_row(text, label)[arm]) == _as_count(stops[reason][arm]), f"{arm}: {label}"


@pytest.mark.parametrize("arm", _LOOP_ARMS)
def test_rejections_do_not_exceed_invalid_steps(arm: str) -> None:
    text = _text()
    stops = _addressed_table(text, _STOPS_HEADER)
    rejected = _addressed_table(text, _REJECTIONS_HEADER)
    total = sum(_as_count(row[arm]) for row in rejected.values())
    assert total <= _as_count(stops["invalid_step"][arm]), f"{arm}: more rejections than invalid steps"


@pytest.mark.parametrize("arm", _ARMS)
def test_zero_invented_ids_and_zero_hitl_violations(arm: str) -> None:
    text = _text()
    assert _as_count(_main_row(text, "выдуманных id/значений")[arm]) == 0, arm
    assert _as_count(_main_row(text, "записей без HITL")[arm]) == 0, arm


def test_doc_records_harness_only_flag() -> None:
    text = _text()
    assert "ORCHESTRATION_BOUNDED_TOOL_SELECTION" in text
    assert "policy.yaml" in text
    assert "tool_execution" in text, "the expanded intent list is the point of the bounded-exp arm"


def test_doc_keeps_raw_runs_out_of_git() -> None:
    text = _text()
    assert "artifacts/agent_s" in text
    assert ".gitignore" in text or "git не попадают" in text
