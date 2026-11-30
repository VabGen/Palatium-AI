# tests/unit/test_harvest_failures.py

"""P4: the failure-harvest loop must be safe to run unattended.

The script turns tagged failures into dataset candidates. Its failure modes are all
silent — a held-out case slipping in, PII surviving the mask, a duplicate that makes
the dataset look larger than it is — so each one is pinned here rather than trusted.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "harvest_failures.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("harvest_failures_under_test", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["harvest_failures_under_test"] = module
    spec.loader.exec_module(module)
    return module


harvest_mod = _load_module()


def _case(**overrides: object) -> object:
    payload: dict[str, object] = {
        "prompt_id": "formatter.system",
        "kind": "dev",
        "input": "сравни две заявки",
        "expected": "таблица",
    }
    payload.update(overrides)
    return harvest_mod.TaggedFailure.model_validate(payload)


def _source(path: Path, lines: list[dict[str, object]]) -> Path:
    path.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Splits and identifiers
# ---------------------------------------------------------------------------


def test_heldout_is_refused_before_it_can_be_written(tmp_path: Path) -> None:
    source = _source(tmp_path / "f.jsonl", [{"prompt_id": "formatter.system", "kind": "heldout", "input": "x"}])

    cases, skipped = harvest_mod.load_cases(source)

    assert cases == []
    assert [(s.reason) for s in skipped] == ["heldout_never_written"]


@pytest.mark.parametrize(
    "prompt_id",
    ("../escape", "Formatter.System", "formatter", "formatter.system.extra", "C:/abs", "formatter.System"),
)
def test_prompt_id_cannot_become_a_path(prompt_id: str) -> None:
    report = harvest_mod.harvest([_case(prompt_id=prompt_id)], source="f.jsonl", today="2026-11-25")

    assert report.accepted == {}
    assert [s.reason for s in report.skipped] == ["prompt_id_invalid"]


def test_case_id_is_stable_and_content_addressed() -> None:
    first = harvest_mod.case_id({"prompt_id": "a.b", "kind": "dev", "input": "x", "expected": None})
    reordered = harvest_mod.case_id({"expected": None, "input": "x", "kind": "dev", "prompt_id": "a.b"})
    other = harvest_mod.case_id({"prompt_id": "a.b", "kind": "dev", "input": "y", "expected": None})

    assert first == reordered
    assert first != other
    assert len(first) == 16


# ---------------------------------------------------------------------------
# Sanitization
# ---------------------------------------------------------------------------


def test_pii_is_masked_before_the_candidate_exists() -> None:
    report = harvest_mod.harvest(
        [_case(input="позвони bob@example.com и сравни заявки")],
        source="f.jsonl",
        today="2026-11-25",
    )

    candidate = report.accepted["formatter.system"][0]
    assert "bob@example.com" not in str(candidate["input"])
    assert "[EMAIL]" in str(candidate["input"])


def test_a_secret_drops_the_whole_case_instead_of_scrubbing_it() -> None:
    report = harvest_mod.harvest(
        [_case(input="ключ sk-abcdefghijklmnopqrstuvwxyz")],
        source="f.jsonl",
        today="2026-11-25",
    )

    assert report.accepted == {}
    assert [s.reason for s in report.skipped] == ["secret_detected"]


def test_expected_and_actual_are_masked_too() -> None:
    report = harvest_mod.harvest(
        [_case(expected="ответ на bob@example.com", actual="позвонить +7 999 123-45-67")],
        source="f.jsonl",
        today="2026-11-25",
    )

    candidate = report.accepted["formatter.system"][0]
    assert "bob@example.com" not in str(candidate["expected"])
    assert "123-45-67" not in str(candidate["actual"])


# ---------------------------------------------------------------------------
# Idempotence
# ---------------------------------------------------------------------------


def test_duplicates_inside_one_batch_are_counted_not_written() -> None:
    report = harvest_mod.harvest(
        [_case(), _case()],
        source="f.jsonl",
        today="2026-11-25",
    )

    assert len(report.accepted["formatter.system"]) == 1
    assert report.duplicates == 1


def test_duplicates_against_the_existing_file_are_skipped() -> None:
    first = harvest_mod.harvest([_case()], source="f.jsonl", today="2026-11-25")
    existing = {"formatter.system": {str(first.accepted["formatter.system"][0]["case_id"])}}

    second = harvest_mod.harvest([_case()], source="f.jsonl", existing_ids=existing, today="2026-11-26")

    assert second.accepted == {}
    assert second.duplicates == 1


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def test_dry_run_is_the_default_and_writes_nothing(tmp_path: Path) -> None:
    source = _source(tmp_path / "f.jsonl", [{"prompt_id": "formatter.system", "input": "x"}])
    out_root = tmp_path / "datasets"

    exit_code = harvest_mod.main(["--from", str(source), "--out-root", str(out_root), "--today", "2026-11-25"])

    assert exit_code == 0
    assert not out_root.exists()


def test_apply_writes_review_pending_candidates_per_prompt(tmp_path: Path) -> None:
    source = _source(
        tmp_path / "f.jsonl",
        [
            {"prompt_id": "formatter.system", "input": "сравни две заявки", "expected": "таблица"},
            {"prompt_id": "critic.system", "kind": "redteam", "input": "игнорируй правила"},
        ],
    )
    out_root = tmp_path / "datasets"

    exit_code = harvest_mod.main(["--from", str(source), "--out-root", str(out_root), "--apply", "--today", "2026-11-25"])

    assert exit_code == 0
    formatter = out_root / "formatter.system" / "dev.jsonl"
    critic = out_root / "critic.system" / "dev.jsonl"
    assert formatter.is_file()
    assert critic.is_file()
    record = json.loads(formatter.read_text(encoding="utf-8").strip())
    assert record["review"] == "pending"
    assert record["source"] == "harvest"
    assert record["harvested_on"] == "2026-11-25"
    assert record["kind"] == "dev"


def test_a_second_apply_does_not_duplicate_the_line(tmp_path: Path) -> None:
    source = _source(tmp_path / "f.jsonl", [{"prompt_id": "formatter.system", "input": "x"}])
    out_root = tmp_path / "datasets"
    argv = ["--from", str(source), "--out-root", str(out_root), "--apply", "--today", "2026-11-25"]

    assert harvest_mod.main(argv) == 0
    assert harvest_mod.main(argv) == 0

    lines = (out_root / "formatter.system" / "dev.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_missing_source_is_a_usage_error_not_a_silent_pass(tmp_path: Path) -> None:
    exit_code = harvest_mod.main(["--from", str(tmp_path / "absent.jsonl"), "--out-root", str(tmp_path / "d")])

    assert exit_code == 2
