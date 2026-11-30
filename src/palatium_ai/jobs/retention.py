# src/palatium_ai/jobs/retention.py

"""CLI entry: ``python -m palatium_ai.jobs.retention`` (ADR 0002).

Dry-run by default. Destructive execute requires ``--execute`` or
``RETENTION_EXECUTE=true``.

Exit code describes the **retention** pass only. The verified-re-confirmation count printed at
the end is a measurement (ADR 0008, memory-max-pro §18): a database without the aggregate
function, or a failing query, is reported as ``not measured (<reason>)`` and never turns a
finished (possibly destructive) pass into a failure — its report is the only record of what
the pass did.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.application.services.retention import (
    RetentionClassError,
    RetentionOrchestrator,
    VerifiedReconfirmReporter,
    retention_windows_from_settings,
)
from palatium_ai.application.services.retention.orchestrator import RetentionRunResult
from palatium_ai.core.config import get_settings
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.attachments.policies import AttachmentIntakePolicy, AttachmentLimits
from palatium_ai.domain.policies.retention import (
    ALL_RETENTION_CLASSES,
    MEMORY_RETENTION_CLASSES,
    RetentionClass,
    RetentionPolicy,
    RetentionWindows,
)
from palatium_ai.domain.ports.retention import RetentionClassHandler, RetentionClassReport
from palatium_ai.infrastructure.blob.factory import build_blob_store
from palatium_ai.infrastructure.database.runtime import create_session_factory
from palatium_ai.infrastructure.graph.factory import build_graph_fact_retention_port
from palatium_ai.infrastructure.memory.reconfirm_report import PostgresVerifiedReconfirmPort
from palatium_ai.infrastructure.memory.residual_thread_report import PostgresResidualThreadPort
from palatium_ai.infrastructure.retention import (
    AttachmentRetentionHandler,
    CheckpointerRetentionHandler,
    KnowledgeOrphanRetentionHandler,
    MemoryRetentionHandler,
    Neo4jFactRetentionHandler,
    SessionTranscriptRetentionHandler,
)
from palatium_ai.infrastructure.retention.sanitation_backup_handler import (
    DEFAULT_SANITATION_BACKUP_DIR,
    SanitationBackupRetentionHandler,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from palatium_ai.application.services.retention.verified_reconfirm import VerifiedReconfirmReport
    from palatium_ai.core.config.settings import Settings
    from palatium_ai.domain.ports.blob_store import BlobStorePort
    from palatium_ai.domain.ports.retention import GraphFactRetentionPort

logger = get_logger(__name__)

EXIT_SUCCESS = 0
EXIT_INVALID_CONFIG = 2
EXIT_RUNTIME_ERROR = 3

_ATTACHMENT_CLASSES: tuple[RetentionClass, ...] = (
    "attachment_attach",
    "attachment_index",
    "attachment_pii",
)
_DB_CLASSES: frozenset[RetentionClass] = frozenset(
    {
        "session_transcript",
        "checkpointer",
        "knowledge_orphan",
        *MEMORY_RETENTION_CLASSES,
        *_ATTACHMENT_CLASSES,
        # Needs a graph driver, not the session factory, but selecting it alone must still
        # take the wired path — otherwise the class falls through to a policy snapshot.
        "neo4j_memory_fact",
    }
)


class _NoGraphRetentionHandler:
    """``neo4j_memory_fact`` without a graph: say so, do not pretend to measure.

    Registered instead of leaving the class to ``PolicySnapshotHandler`` so the report names
    the actual reason (``graph_backend=in_memory``) rather than a generic
    ``policy:`` line that reads like "nothing was due".
    """

    retention_class: RetentionClass = "neo4j_memory_fact"

    def __init__(self, *, backend: str) -> None:
        self._backend = backend

    async def plan(self, *, limit: int) -> RetentionClassReport:
        decision = RetentionPolicy.decide(self.retention_class)
        return RetentionClassReport(
            retention_class=self.retention_class,
            action=decision.action,
            candidates=0,
            detail=f"not_measured:graph_backend={self._backend};batch_cap={limit}",
        )

    async def execute(self, *, limit: int) -> RetentionClassReport:
        # No graph to touch: execute has nothing more to say than plan.
        return await self.plan(limit=limit)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Global retention orchestrator. Dry-run by default.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply dispositions (default: plan/report only).",
    )
    parser.add_argument(
        "--class",
        dest="retention_class",
        action="append",
        choices=list(ALL_RETENTION_CLASSES),
        help="Limit to one or more RetentionClass values (repeatable).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Override RETENTION_BATCH_SIZE for this run.",
    )
    parser.add_argument(
        "--list-classes",
        action="store_true",
        help="Print RetentionClass identifiers and exit.",
    )
    parser.add_argument(
        "--sanitation-backup-dir",
        type=Path,
        default=DEFAULT_SANITATION_BACKUP_DIR,
        metavar="PATH",
        help=(
            "Directory of sanitation backup files rotated by class 'sanitation_backup' "
            f"(default: {DEFAULT_SANITATION_BACKUP_DIR})."
        ),
    )
    return parser


def _emit(message: str, *, error: bool = False) -> None:
    """CLI operator output (CronJob logs); not application structlog."""
    stream = sys.stderr if error else sys.stdout
    print(message, file=stream)  # intentional CLI stdout/stderr for operators


def _attachment_limits(settings: Settings) -> AttachmentLimits:
    cfg = settings.attachments
    return AttachmentLimits(
        max_size_bytes=cfg.max_size_bytes,
        max_chunk_bytes=cfg.max_chunk_bytes,
        max_attachments_per_turn=cfg.max_attachments_per_turn,
        max_filename_chars=cfg.max_filename_chars,
        presigned_url_ttl_seconds=cfg.presigned_url_ttl_seconds,
        attach_ttl_seconds=cfg.attach_ttl_seconds,
        index_retention_days=cfg.index_retention_days,
        retention_sweep_batch=cfg.sweep_batch_size,
        orphan_grace_seconds=cfg.orphan_grace_seconds,
    )


def _handlers_for(
    session_factory: async_sessionmaker[AsyncSession],
    windows: RetentionWindows,
    *,
    blob_store: BlobStorePort,
    settings: Settings,
    sanitation_backup_dir: Path | None = None,
    graph_retention: GraphFactRetentionPort | None = None,
) -> dict[RetentionClass, RetentionClassHandler]:
    limits = _attachment_limits(settings)
    handlers: dict[RetentionClass, RetentionClassHandler] = {
        "session_transcript": SessionTranscriptRetentionHandler(session_factory, windows=windows),
        "sanitation_backup": SanitationBackupRetentionHandler(
            windows=windows,
            backup_dir=sanitation_backup_dir or DEFAULT_SANITATION_BACKUP_DIR,
        ),
        "checkpointer": CheckpointerRetentionHandler(session_factory, windows=windows),
        "knowledge_orphan": KnowledgeOrphanRetentionHandler(session_factory, windows=windows),
    }
    for memory_class in MEMORY_RETENTION_CLASSES:
        handlers[memory_class] = MemoryRetentionHandler(
            session_factory,
            retention_class=memory_class,
            windows=windows,
        )
    for attachment_class in _ATTACHMENT_CLASSES:
        handlers[attachment_class] = AttachmentRetentionHandler(
            session_factory,
            retention_class=attachment_class,
            windows=windows,
            blob_store=blob_store,
            pending_ttl_seconds=limits.presigned_url_ttl_seconds,
            max_chunk_part_index=AttachmentIntakePolicy.max_chunk_part_index(limits),
            orphan_grace_seconds=limits.orphan_grace_seconds,
        )
    # The graph class never disappears from the report: with no graph it says so by name.
    if graph_retention is None:
        handlers["neo4j_memory_fact"] = _NoGraphRetentionHandler(
            backend=settings.memory.graph_query_backend,
        )
    else:
        handlers["neo4j_memory_fact"] = Neo4jFactRetentionHandler(graph_retention, windows=windows)
    return handlers


def _emit_reconfirm(report: VerifiedReconfirmReport | None, reason: str | None) -> None:
    """Print one status line: a withheld or unmeasured cohort must not look like a measured zero.

    Three states, deliberately distinct:

    * ``due=N`` — measured, ``N`` facts end their period within the lead window;
    * ``suppressed`` — measured, but the cohort is below the k-anonymity floor, so the number
      would name a person and is withheld;
    * ``not measured (reason)`` — no count exists: the run touched no database, or the query
      failed. Printing ``0`` here would be a lie the dashboard cannot detect.
    """
    if report is None:
        _emit(f"  verified-reconfirm: not measured ({reason or 'unknown reason'})", error=True)
        return
    if report.suppressed:
        _emit(
            f"  verified-reconfirm: suppressed (cohort<{report.min_cohort}) "
            f"ceiling_days={report.max_days} lead_days={report.lead_days}"
        )
        return
    _emit(f"  verified-reconfirm: due={report.due} ceiling_days={report.max_days} lead_days={report.lead_days}")


async def _measure_reconfirm(
    session_factory: async_sessionmaker[AsyncSession],
    windows: RetentionWindows,
) -> tuple[VerifiedReconfirmReport | None, str | None]:
    """Count due facts, or return the failure *type* — never raise into the retention run.

    This is the CLI boundary for a report-only measurement, which is why the catch is broad:
    the realistic failure (``ProgrammingError``: the aggregate function from migration
    ``q7r8s9t0u1v2`` is absent) is not an ``OSError``/``RuntimeError``/``ValueError``, so the
    job's own handler would miss it and the process would die with a traceback *after* a
    destructive ``--execute`` pass. The exception class is enough to tell "migration missing"
    from "connection lost"; the message is not echoed because database errors quote statements.
    """
    try:
        report = await VerifiedReconfirmReporter(
            PostgresVerifiedReconfirmPort(session_factory),
            windows=windows,
        ).run()
    except Exception as exc:  # noqa: BLE001  # CLI boundary: a report-only metric cannot fail retention
        logger.error("retention.reconfirm_not_measured", error_type=type(exc).__name__)
        return None, type(exc).__name__
    return report, None


def _emit_residual(rows: int | None, reason: str | None) -> None:
    """Print the residual-thread count, or why it has no value.

    Two states, and no third: ``rows=N`` is measured (``N`` may honestly be ``0``), while
    ``not measured (reason)`` means the number does not exist. Printing ``0`` for "the query
    never ran" would read as "no residue" — the exact false comfort this measurement removes.
    """
    if rows is None:
        _emit(f"  residual-thread-rows: not measured ({reason or 'unknown reason'})", error=True)
        return
    _emit(f"  residual-thread-rows: rows={rows}")


async def _measure_residual(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[int | None, str | None]:
    """Count residual thread-owned rows, or return the failure *type*.

    Report-only, so the catch is broad for the same reason as ``_measure_reconfirm``: a
    missing migration must degrade to "not measured", not kill a retention pass that may be
    running with ``--execute``.
    """
    try:
        rows = await PostgresResidualThreadPort(session_factory).count_rows()
    except Exception as exc:  # noqa: BLE001  # CLI boundary: a report-only metric cannot fail retention
        logger.error("retention.residual_threads_not_measured", error_type=type(exc).__name__)
        return None, type(exc).__name__
    agent_metrics.record_memory_residual_thread_rows(rows=rows)
    return rows, None


def _emit_run_result(result: RetentionRunResult, *, partial: bool = False) -> None:
    """Print the pass header and one line per reported class.

    Shared by the success path and the failure path: a partial report must have exactly the
    same shape as a full one, otherwise "the pass died after class 3" looks like "3 classes
    were requested".
    """
    mode = "dry-run" if result.dry_run else "execute"
    title = f"retention job ({mode}, partial)" if partial else f"retention job ({mode})"
    _emit(title)
    _emit(f"  classes: {len(result.reports)}")
    for report in result.reports:
        detail = f" ({report.detail})" if report.detail else ""
        _emit(
            f"  - {report.retention_class}: action={report.action} "
            f"candidates={report.candidates} acted={report.acted} "
            f"held={report.held} failed={report.failed}{detail}"
        )


async def _close_graph_retention(port: GraphFactRetentionPort | None) -> None:
    """Close the run's graph driver without letting a close error mask the pass result.

    The pass may have been destructive; a driver that refuses to shut down cleanly is a
    resource warning, not a reason to turn a completed erase into exit code 3.
    """
    if port is None:
        return
    try:
        await port.aclose()
    except Exception as exc:  # noqa: BLE001  # CLI boundary: close must not mask the pass result
        logger.warning("retention.graph_driver_close_failed", error_type=type(exc).__name__)


async def _async_main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.list_classes:
        for name in ALL_RETENTION_CLASSES:
            _emit(name)
        return EXIT_SUCCESS

    settings = get_settings()
    windows = retention_windows_from_settings(settings)
    if args.batch_size is not None:
        if args.batch_size < 1:
            parser.error("--batch-size must be >= 1")
        windows = windows.model_copy(update={"batch_size": args.batch_size})

    dry_run = not (args.execute or settings.retention.execute)
    classes: tuple[RetentionClass, ...] | None = None
    if args.retention_class:
        classes = tuple(args.retention_class)

    needs_db = classes is None or any(name in _DB_CLASSES for name in (classes or ()))
    result: RetentionRunResult
    # ``None`` for a run that touches no database: the count needs a live cluster, and a
    # zero printed for "not measured" would be a lie. The reason is printed, so the third
    # state is never silent.
    reconfirm: VerifiedReconfirmReport | None = None
    reconfirm_gap: str | None = "no database access"
    # Same three states for the residual-thread count: measured / not measured (reason).
    residual: int | None = None
    residual_gap: str | None = "no database access"
    engine: AsyncEngine | None = None
    # Owned by this run only: built when the graph backend allows it, closed in ``finally``
    # so a one-shot CronJob does not leave a driver to the interpreter's exit.
    graph_retention: GraphFactRetentionPort | None = None
    try:
        if not needs_db:
            orchestrator = RetentionOrchestrator(windows=windows)
            # File-backed class: its handler needs no database, so selecting it alone
            # (`--class sanitation_backup`) must still rotate instead of printing a policy.
            orchestrator.register(
                SanitationBackupRetentionHandler(
                    windows=windows,
                    backup_dir=args.sanitation_backup_dir,
                )
            )
            result = await orchestrator.run(classes=classes, dry_run=dry_run)
        else:
            engine, session_factory = create_session_factory(settings)
            graph_retention = build_graph_fact_retention_port(settings)
            blob_store = build_blob_store(settings)
            orchestrator = RetentionOrchestrator(
                windows=windows,
                handlers=_handlers_for(
                    session_factory,
                    windows,
                    blob_store=blob_store,
                    settings=settings,
                    sanitation_backup_dir=args.sanitation_backup_dir,
                    graph_retention=graph_retention,
                ),
            )
            result = await orchestrator.run(classes=classes, dry_run=dry_run)
            # Report-only measurement (ADR 0008): one aggregate query, no writes, no keys.
            # It runs in dry-run too — the number is read-only by construction. It cannot
            # fail this run: ``_measure_reconfirm`` catches its own errors (see its docstring).
            reconfirm, reconfirm_gap = await _measure_reconfirm(session_factory, windows)
            residual, residual_gap = await _measure_residual(session_factory)
    except RetentionClassError as exc:
        # The reports of the classes that finished are the only record of this pass — on
        # ``--execute`` they are its audit trail. Print them before the failure line, then
        # fail the run: the pass is still sequential and stops at the first broken class.
        _emit_run_result(RetentionRunResult(dry_run=dry_run, reports=exc.completed), partial=True)
        _emit(f"[ERROR] {exc}", error=True)
        _emit_reconfirm(None, "retention pass failed")
        _emit_residual(None, "retention pass failed")
        return EXIT_RUNTIME_ERROR
    except (OSError, RuntimeError, ValueError, SQLAlchemyError) as exc:
        # A DB error quotes the failing statement *and its bound parameters*, and retention
        # parameters include tenant ids: the type is the loggable part here.
        detail = type(exc).__name__ if isinstance(exc, SQLAlchemyError) else str(exc)
        logger.error("retention.job_failed", error=detail, error_type=type(exc).__name__)
        _emit(f"[ERROR] retention job failed: {detail}", error=True)
        _emit_reconfirm(None, "retention pass failed")
        _emit_residual(None, "retention pass failed")
        return EXIT_RUNTIME_ERROR
    finally:
        await _close_graph_retention(graph_retention)
        if engine is not None:
            await engine.dispose()

    _emit_run_result(result)
    _emit_reconfirm(reconfirm, reconfirm_gap)
    _emit_residual(residual, residual_gap)
    return EXIT_SUCCESS


def main(argv: list[str] | None = None) -> int:
    """Sync CLI wrapper for CronJob / compose one-shot."""
    return asyncio.run(_async_main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
