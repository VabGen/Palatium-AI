#!/usr/bin/env python
r"""Measure the latency the memory embedding rerank adds to a turn (disposable DB only).

What is measured
----------------
Both sides of ``MEMORY_EMBEDDING_RERANK``, on the *same* rows, in the *same* process:

* **plain** — ``PostgresMemoryPort.search`` exactly as ``bootstrap._build_memory_port``
  builds it with the flag off (FTS + vector when a memory embedding client exists);
* **rerank** — ``EmbeddingRerankMemoryPort(plain, embeddings).search`` (the flag on):
  over-fetch, then one embedding call over ``query + candidates``.

So the delta is the real product delta for one namespace, not a synthetic benchmark. The
per-turn number multiplies by :data:`NAMESPACES_PER_TURN` (3) because recall reads the
thread, user and org buckets on every turn.

Why the numbers are a lower bound
---------------------------------
The query carries a fresh nonce (``probe-<uuid4>``) so no cache can answer it, but the
*seeded candidate texts* are stable across iterations, so a provider-side embedding cache
may serve them. That flatters the rerank side. ``--cold-every`` re-seeds one namespace per
that many iterations so the report contains both a warm and a cold reading, and
``provenance.json`` says which is which instead of presenting one as the other.

Safety
------
* Refuses anything but the disposable cluster: ``scripts.db_target_guard.py`` is the same
  predicate the rest of the repo uses (``127.0.0.1:55432`` + ``POSTGRES_DB=*_disposable``).
* Writes only into a private probe namespace (`rerank-probe-<hex>`), and deletes it in
  ``finally`` — a failed run leaves nothing behind to be mistaken for user memory.
* No new env key: it reads existing settings and never writes ``env/.env``.

Usage
-----
    uv run python scripts/db_target_guard.py && \\
        uv run python scripts/measure_rerank_latency.py --iterations 50 --warmup 5

Exit codes: ``0`` measured and written, ``2`` refused (wrong DB target / no rerank client),
``3`` runtime failure.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import os
import platform
import shutil
import subprocess
import sys

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from types import ModuleType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from palatium_ai.core.config import get_settings
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.memory.namespaces import (
    org_namespace,
    thread_namespace,
    user_namespace,
)
from palatium_ai.domain.policies.retention import RetentionWindows
from palatium_ai.infrastructure.database.runtime import create_session_factory
from palatium_ai.infrastructure.embeddings.factory import create_embedding_client_for_schema
from palatium_ai.infrastructure.llm.shared_transport import aclose_shared_client_sessions
from palatium_ai.infrastructure.memory.embedding_rerank import EmbeddingRerankMemoryPort
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from palatium_ai.core.config.settings import Settings
    from palatium_ai.domain.ports.embeddings import EmbeddingPort

logger = get_logger(__name__)

EXIT_SUCCESS = 0
EXIT_REFUSED = 2
EXIT_RUNTIME_ERROR = 3

#: Recall reads three buckets per turn (thread, user, org); the per-turn cost is 3×.
NAMESPACES_PER_TURN = 3
#: ``EmbeddingRerankMemoryPort`` over-fetches this many times ``limit`` (see its ``__init__``).
RERANK_OVERFETCH = 3
#: ``limit`` the product asks for on a recall turn.
SEARCH_LIMIT = 8
#: Every seeded text carries these words so FTS has something to match besides the nonce.
_QUERY_SEED = "память реранк бюджет"
_RESULTS_DIR = Path("docs/hardening/results")
#: Resolved once at import: ``Path.resolve()`` is blocking I/O and this file runs in a loop.
_REPO_ROOT = Path(__file__).resolve().parents[1]
#: A guard that hangs must not hang the measurement.
_GUARD_TIMEOUT_SECONDS = 30


def _settings_projection(settings: Settings) -> dict[str, object]:
    """Whitelist of non-secret knobs the reading depends on (no keys, no URLs with creds)."""
    memory = settings.memory
    return {
        "memory_backend": memory.backend,
        "hybrid_fusion": memory.hybrid_fusion,
        "rrf_k": memory.rrf_k,
        "embedding_rerank": memory.embedding_rerank,
        "recall_min_confidence": memory.recall_min_confidence,
        "search_limit": SEARCH_LIMIT,
        "rerank_overfetch": RERANK_OVERFETCH,
        "namespaces_per_turn": NAMESPACES_PER_TURN,
    }


def _db_target_guard_module() -> ModuleType:
    """Load ``scripts/db_target_guard.py`` by path (the harness runs as a standalone script).

    ``python scripts/measure_rerank_latency.py`` puts ``scripts/`` — not the repo root — on
    ``sys.path``, so ``import scripts.db_target_guard`` would fail exactly where the marker
    matters. Loading the file keeps one source of truth for the suffix instead of copying
    the literal into the provenance code.
    """
    spec = importlib.util.spec_from_file_location(
        "_measure_rerank_db_target_guard",
        _REPO_ROOT / "scripts" / "db_target_guard.py",
    )
    if spec is None or spec.loader is None:  # pragma: no cover - the file lives in the repo
        raise RuntimeError("db_target_guard.py is missing; cannot describe the measured target")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git_rev(repo_root: Path) -> str:
    """Short commit, or ``unknown`` — provenance must not fail the measurement."""
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        completed = subprocess.run(  # noqa: S603  # fixed argv, no shell, no user input
            [git, "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except OSError, subprocess.SubprocessError:
        return "unknown"
    return completed.stdout.strip() or "unknown"


def percentile(samples: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile: p95 of 50 samples is the 48th value, not an interpolation.

    Nearest-rank is deliberate: an interpolated p95 of 50 samples invents a latency that
    was never observed, and the whole point of this file is "what the operator will see".
    """
    if not samples:
        return 0.0
    ordered = sorted(samples)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _summary(samples: Sequence[float]) -> dict[str, float | int]:
    return {
        "n": len(samples),
        "p50_ms": round(percentile(samples, 0.50), 2),
        "p95_ms": round(percentile(samples, 0.95), 2),
        "max_ms": round(max(samples), 2) if samples else 0.0,
    }


def _ratio(numerator: float, denominator: float) -> float | None:
    """Rerank/plain ratio; ``None`` when the baseline is too small to divide by."""
    if denominator <= 0.0:
        return None
    return round(numerator / denominator, 3)


def _guard_passes() -> bool:
    """Run ``scripts/db_target_guard.py`` as a subprocess: one predicate for the whole repo.

    Importing it would need the repo root on ``sys.path`` (direct script execution puts the
    script's directory there instead), and copying the predicate is how a benchmark ends up
    writing to the working database. The guard is connection-free and prints the verified
    target, so this stays a pre-flight check, not a second implementation.
    """
    try:
        completed = subprocess.run(  # noqa: S603  # fixed argv, no shell, no user input
            [sys.executable, str(_REPO_ROOT / "scripts" / "db_target_guard.py")],
            capture_output=True,
            text=True,
            check=False,
            timeout=_GUARD_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"measure_rerank_latency: cannot run the db-target guard ({type(exc).__name__})", file=sys.stderr)
        return False
    if completed.returncode != 0:
        print(completed.stderr.strip(), file=sys.stderr)
        return False
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Measure plain vs reranked memory search latency on the disposable database. "
            "Refused unless POSTGRES_HOST/PORT/DB are the disposable target."
        ),
    )
    parser.add_argument("--iterations", type=int, default=50, help="Measured iterations per namespace (default 50).")
    parser.add_argument("--warmup", type=int, default=5, help="Discarded iterations before measuring (default 5).")
    parser.add_argument("--rows", type=int, default=SEARCH_LIMIT * RERANK_OVERFETCH, help="Seeded rows per namespace.")
    parser.add_argument(
        "--cold-every",
        type=int,
        default=10,
        metavar="N",
        help="Re-seed the namespace every N iterations so one cold reading exists (0 = never).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_RESULTS_DIR,
        metavar="PATH",
        help=f"Where the result directory is written (default: {_RESULTS_DIR}).",
    )
    parser.add_argument("--label", default="rerank-latency", help="Directory prefix for this run.")
    return parser


def _namespace_plan(probe: str) -> list[tuple[tuple[str, ...], str]]:
    """The three buckets a turn reads, each with the owner string its rows live under."""
    return [
        (thread_namespace(probe), f"thread:{probe}"),
        (user_namespace(probe), probe),
        (org_namespace(probe), f"org:{probe}"),
    ]


async def _seed(
    port: PostgresMemoryPort,
    *,
    plan: Sequence[tuple[tuple[str, ...], str]],
    rows: int,
    nonce: str,
) -> None:
    for namespace, _owner in plan:
        for index in range(rows):
            await port.put(
                namespace=namespace,
                key=f"probe-{index:03d}",
                value={"text": f"{_QUERY_SEED} строка {index:03d} {nonce}", "importance": 0.5},
            )


async def _cleanup(
    port: PostgresMemoryPort,
    *,
    plan: Sequence[tuple[tuple[str, ...], str]],
) -> None:
    for namespace, owner in plan:
        await port.clear_namespace(user_id=owner, namespaces=(namespace,))


async def _measure(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    embeddings: EmbeddingPort,
    settings: Settings,
    args: argparse.Namespace,
) -> dict[str, Any]:
    probe = f"rerank-probe-{uuid4().hex[:12]}"
    plan = _namespace_plan(probe)
    plain = PostgresMemoryPort(
        session_factory,
        embeddings=embeddings,
        retention_windows=RetentionWindows(),
        hybrid_fusion=settings.memory.hybrid_fusion,
        rrf_k=settings.memory.rrf_k,
    )
    reranked = EmbeddingRerankMemoryPort(plain, embeddings, overfetch=RERANK_OVERFETCH)

    plain_ms: dict[str, list[float]] = {f"{i}": [] for i, _ in enumerate(plan)}
    rerank_ms: dict[str, list[float]] = {f"{i}": [] for i, _ in enumerate(plan)}
    cold_nonce = uuid4().hex[:8]
    await _seed(plain, plan=plan, rows=args.rows, nonce=cold_nonce)
    try:
        total = args.warmup + args.iterations
        for step in range(total):
            measured = step >= args.warmup
            nonce = uuid4().hex[:8]
            if args.cold_every and measured and (step - args.warmup) % args.cold_every == 0:
                # Cold reading: fresh candidate texts, so no embedding cache can serve them.
                await _seed(plain, plan=plan, rows=args.rows, nonce=nonce)
            for slot, (namespace, _owner) in enumerate(plan):
                query = f"{_QUERY_SEED} probe-{nonce}"
                started = perf_counter()
                await plain.search(namespace=namespace, query=query, limit=SEARCH_LIMIT)
                plain_elapsed = (perf_counter() - started) * 1000.0
                started = perf_counter()
                await reranked.search(namespace=namespace, query=query, limit=SEARCH_LIMIT)
                rerank_elapsed = (perf_counter() - started) * 1000.0
                if measured:
                    plain_ms[str(slot)].append(plain_elapsed)
                    rerank_ms[str(slot)].append(rerank_elapsed)
        per_namespace: dict[str, dict[str, object]] = {
            f"{slot}": {
                "namespace": "/".join(plan[slot][0]),
                "plain": _summary(plain_ms[f"{slot}"]),
                "rerank": _summary(rerank_ms[f"{slot}"]),
            }
            for slot in range(len(plan))
        }
        for entry in per_namespace.values():
            entry["ratio_p95"] = _ratio(
                float(entry["rerank"]["p95_ms"]),  # type: ignore[index]
                float(entry["plain"]["p95_ms"]),  # type: ignore[index]
            )
        # Per-turn = the turn touched all three namespaces; sums are per iteration, so the
        # distribution is built from iteration totals rather than from p95 + p95.
        plain_turn = [sum(plain_ms[str(slot)][i] for slot in range(len(plan))) for i in range(args.iterations)]
        rerank_turn = [sum(rerank_ms[str(slot)][i] for slot in range(len(plan))) for i in range(args.iterations)]
        turn = {
            "plain": _summary(plain_turn),
            "rerank": _summary(rerank_turn),
            "delta_p95_ms": round(
                percentile(rerank_turn, 0.95) - percentile(plain_turn, 0.95),
                2,
            ),
        }
        turn["ratio_p95"] = _ratio(float(turn["rerank"]["p95_ms"]), float(turn["plain"]["p95_ms"]))  # type: ignore[index]
        return {
            "probe_namespace": probe,
            "iterations": args.iterations,
            "warmup": args.warmup,
            "rows_per_namespace": args.rows,
            "cold_every": args.cold_every,
            "per_namespace": per_namespace,
            "per_turn": turn,
        }
    finally:
        await _cleanup(plain, plan=plan)


def _write(
    *,
    payload: dict[str, Any],
    provenance: dict[str, Any],
    out_dir: Path,
    label: str,
    started_at: datetime,
) -> Path:
    # The directory stamp is the measurement *start* (same instant as
    # ``provenance.measured_at_utc``): a run that ends at 23:59:59Z must not be
    # filed under tomorrow's date.
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    target = out_dir / f"{label}-{stamp}"
    target.mkdir(parents=True, exist_ok=True)
    (target / "metrics.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "provenance.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def _provenance(*, settings: Settings, started_at: datetime, args: argparse.Namespace) -> dict[str, Any]:
    """What the numbers are conditional on, sourced from the env that was actually used.

    ``db_target``/``db_target_marker`` are read back from ``POSTGRES_*`` rather than written
    as literals: a provenance file that *claims* the disposable cluster while the run hit
    something else is worse than no provenance at all.
    """
    host = os.environ.get("POSTGRES_HOST", "")
    port = os.environ.get("POSTGRES_PORT", "")
    db_name = os.environ.get("POSTGRES_DB", "")
    guard = _db_target_guard_module()
    return {
        "measured_at_utc": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": round((datetime.now(UTC) - started_at).total_seconds(), 2),
        "git_rev": _git_rev(_REPO_ROOT),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "db_target": f"{host}:{port}",
        "db_target_database": db_name,
        "db_target_marker": guard.DISPOSABLE_DB_SUFFIX,
        "db_target_is_disposable": guard.is_disposable_database_name(db_name),
        "settings": _settings_projection(settings),
        "cache_bypass": {
            "query_nonce": "uuid4 per iteration (no cache can hit the query)",
            "candidate_texts": (
                "stable between cold re-seeds → provider embedding cache may serve them; "
                f"cold_every={args.cold_every} re-seeds so both readings exist"
            ),
            "note": "warm readings are a lower bound for the rerank side",
        },
        "harness": "scripts/measure_rerank_latency.py",
        "env_file_modified": False,
    }


async def _run(args: argparse.Namespace) -> int:
    if not _guard_passes():
        return EXIT_REFUSED
    settings = get_settings()
    if settings.memory.backend != "postgres":
        print(
            f"measure_rerank_latency: MEMORY_BACKEND={settings.memory.backend!r} — "
            "the rerank decorator is only wired for postgres",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    embeddings = create_embedding_client_for_schema(settings, "memory")
    if embeddings is None:
        print(
            "measure_rerank_latency: no memory embedding provider configured — "
            "without it the rerank path is a no-op and there is nothing to measure",
            file=sys.stderr,
        )
        return EXIT_REFUSED

    engine, session_factory = create_session_factory(settings)
    started_at = datetime.now(UTC)
    try:
        payload = await _measure(
            session_factory=session_factory,
            embeddings=embeddings,
            settings=settings,
            args=args,
        )
    finally:
        await engine.dispose()
        # The embedding client keeps a shared aiohttp session; without this the interpreter
        # shutdown noise (``sys.meta_path is None``) buries the printed result.
        await aclose_shared_client_sessions()
    provenance = _provenance(settings=settings, started_at=started_at, args=args)
    written = await asyncio.to_thread(
        _write,
        payload=payload,
        provenance=provenance,
        out_dir=args.out_dir,
        label=args.label,
        started_at=started_at,
    )
    turn = payload["per_turn"]
    print(json.dumps({"result_dir": str(written), "per_turn": turn}, ensure_ascii=False, indent=2))
    return EXIT_SUCCESS


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (OSError, RuntimeError, ValueError) as exc:
        # Boundary log: type only, never a message that could carry a query or a DSN.
        logger.error("measure_rerank_latency.failed", error_type=type(exc).__name__)
        return EXIT_RUNTIME_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
