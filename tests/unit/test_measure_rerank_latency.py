"""Pure contracts of the rerank latency harness (no database, no gateway call).

The measurement itself needs the disposable cluster; these tests pin the arithmetic and
the refusal path, which are the parts that silently go wrong (an interpolated p95 invents a
number; a ratio divides by a baseline that was never measured; a wrong DB target is the one
mistake that turns a benchmark into an incident).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from palatium_ai.domain.memory.namespaces import thread_namespace, thread_owner_id, user_namespace
from scripts import measure_rerank_latency as harness


def test_percentile_is_nearest_rank_not_interpolated() -> None:
    samples = [float(value) for value in range(1, 101)]

    # Nearest rank: ceil(0.95 * 100) = 95 → the 95th value, not 95.05.
    assert harness.percentile(samples, 0.95) == 95.0
    assert harness.percentile(samples, 0.50) == 50.0
    assert harness.percentile([7.5], 0.95) == 7.5
    assert harness.percentile([], 0.95) == 0.0


def test_ratio_refuses_to_divide_by_an_unmeasured_baseline() -> None:
    assert harness._ratio(10.0, 4.0) == 2.5
    assert harness._ratio(10.0, 0.0) is None
    assert harness._ratio(0.0, 0.0) is None


def test_parser_defaults_match_the_agreed_protocol() -> None:
    args = harness.build_parser().parse_args([])

    assert args.iterations == 50
    assert args.warmup == 5
    assert args.rows == harness.SEARCH_LIMIT * harness.RERANK_OVERFETCH
    assert args.cold_every == 10


def test_namespace_plan_owner_matches_the_write_path() -> None:
    """The probe must write rows under the same owner string the product writes them under."""
    plan = harness._namespace_plan("probe-1")
    namespaces = [namespace for namespace, _owner in plan]
    owners = {namespace: owner for namespace, owner in plan}

    assert namespaces == [thread_namespace("probe-1"), user_namespace("probe-1"), ("org", "probe-1")]
    assert owners[thread_namespace("probe-1")] == thread_owner_id("probe-1")


@pytest.mark.asyncio()
async def test_run_refuses_a_non_disposable_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """The working compose DB (5434) must be refused before a single row is written."""
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "5434")
    monkeypatch.setenv("POSTGRES_DB", "palatium")

    args = harness.build_parser().parse_args(["--iterations", "1", "--warmup", "0"])
    code = await harness._run(args)

    assert code == harness.EXIT_REFUSED


def test_results_dir_is_inside_the_documented_location() -> None:
    assert harness._RESULTS_DIR == Path("docs/hardening/results")  # noqa: SIM300  # left operand is the contract


def test_result_directory_is_stamped_with_the_measurement_start(tmp_path: Path) -> None:
    """The folder name must match ``provenance.measured_at_utc``, not the finish time.

    A run started at 23:59Z and finished at 00:01Z belongs to the earlier day; filing it by
    finish time would put the numbers under a date on which nothing was measured.
    """
    started_at = datetime(2026, 11, 27, 23, 59, 30, tzinfo=UTC)

    target = harness._write(
        payload={"per_turn": {}},
        provenance={"measured_at_utc": started_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
        out_dir=tmp_path,
        label="rerank-latency",
        started_at=started_at,
    )

    assert target.name == "rerank-latency-20261127T235930Z"
    assert (target / "provenance.json").exists()
    assert (target / "metrics.json").exists()


def test_provenance_reports_the_env_target_instead_of_a_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provenance file that claims the disposable cluster regardless of the real target
    would make every saved number unfalsifiable."""
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "55432")
    monkeypatch.setenv("POSTGRES_DB", "palatium_disposable")
    settings = SimpleNamespace(
        memory=SimpleNamespace(
            backend="postgres",
            hybrid_fusion="rrf",
            rrf_k=60,
            embedding_rerank=False,
            recall_min_confidence=0.7,
        )
    )
    args = harness.build_parser().parse_args([])
    started_at = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC)

    provenance = harness._provenance(settings=settings, started_at=started_at, args=args)

    assert provenance["db_target"] == "127.0.0.1:55432"
    assert provenance["db_target_database"] == "palatium_disposable"
    assert provenance["db_target_is_disposable"] is True
    assert provenance["measured_at_utc"] == "2026-11-27T12:00:00Z"

    monkeypatch.setenv("POSTGRES_DB", "palatium")
    working = harness._provenance(settings=settings, started_at=started_at, args=args)

    assert working["db_target_database"] == "palatium"
    assert working["db_target_is_disposable"] is False
