#!/usr/bin/env python
"""Удалить из существующих тредов реплики, которых не должно быть в диалоге (SPEC-003).

Что удаляется (и почему это не эвристика)
-----------------------------------------
1. ``service_marker`` — реплика содержит служебный маркер ``<<<…>>>``: это внутренний
   протокол (HITL-возобновление, untrusted-фенсы), а не слова человека. Удаляется ``block``:
   вся реплика целиком, где бы маркер ни стоял.
2. ``fact_as_user`` — реплика **дословно** совпала со строкой реестра: факт о пользователе
   когда-то записали как его реплику. Удаляется ``line``.
3. ``test_prompt`` — то же точное совпадение, но строка — тестовая фикстура, попавшая в прод.
   Удаляется ``pair``: вопрос пользователя **и следующий ответ ассистента**. Удалить только
   вопрос — оставить ответ без вопроса (I5).

Реестр (``scripts/history_sanitation_registry.json``) — это список точных строк, а не шаблонов:
запись без ``why_not_pattern`` не принимается, чтобы «почистить по подстроке» нельзя было
протащить под видом реестра. ``sha256`` записи — хеш **содержимого источника** (строки в БД или
в фикстуре), а не текста владельца. Состояние записи выводится из источника и никогда не
хранится в файле: ``proposed`` (нет нигде), ``fixture_verified`` (есть в операторской фикстуре),
``prod_ratified`` (есть в БД, хеш сошёлся), ``drift_detected`` (нашли, но хеш разошёлся).
Ноль найденных строк ратификацией не является. Пустой реестр — валидное состояние: тогда
скрипт удаляет только структурные маркеры и честно печатает нули по двум другим причинам.

Режимы
------
``--dry-run`` (по умолчанию)
    Считает план и печатает отчёт: ``removed_count``, ``by_reason``, ``registry_sha256``,
    состояния записей и по каждому треду — ``seq``/``role``/``reason``/``unit``/``chars``.
    В БД не пишет ничего.
``--report-candidates``
    Ищет **непокрытые** подозрительные реплики по структурным сигнатурам и группирует их:
    текст/счётчик/thread_id. Ничего не удаляет: эвристика (включая нормализацию текста)
    разрешена для обнаружения и запрещена для удаления.
``--apply``
    Требует: все используемые записи ``prod_ratified``; ``--expected-registry-sha256``,
    совпадающий с dry-run отчётом этого скоупа; закрытый R1 (CAS версии ``TurnState`` под
    замком треда); отсутствие ``TurnState``-ссылок на удаляемые реплики. Затем пишет бэкап
    удаляемых реплик (полная строка, не только текст), удаляет их адресно по id, проверяет
    I4/I5 и сохранность ``sessions.context`` и возвращает строки при нарушении. Без
    ``--thread-id`` отказывается работать: канарейка — один тред, а не вся база.
``--verify-clean``
    Гейт выкатки: код 0 только если просмотрено всё, удалять нечего и подозрений нет.
``--restore-thread PATH``
    Восстановить тред из файла бэкапа и сверить байт-в-байт (по умолчанию dry-run).
``--restore-drill``
    Полный цикл на собственном синтетическом треде: вставить → бэкап → удалить → восстановить
    → сверить → убрать за собой. Доказывает, что бэкап восстанавливаем, не трогая данные.
``--ratify-registry``
    Проверить состояние каждой записи: по БД (``prod_ratified`` или ``drift_detected``) либо
    по операторской фикстуре (``--from-fixtures``: только ``fixture_verified``). Код 2, если
    хоть одна запись не ратифицирована нужным источником.
``--fixture-drill PATH``
    Прогнать весь путь санации на фикстуре: ратификация из фикстуры, dry-run, бэкап, удаление,
    I4/I5, сохранность ``sessions.context``, идемпотентность и restore-drill. Состояние записей
    остаётся ``fixture_verified``; прода не касается.

Транскрипт в логи не попадает: отчёт описывает реплики измерениями, а не текстом. Исключение —
``--report-candidates``: он печатает фрагмент находки в консоль оператору, потому что без него
решение «внести в реестр или нет» принять нельзя.

Usage
-----
    uv run python scripts/clean_thread_history.py --dry-run --thread-id telegram:42
    uv run python scripts/clean_thread_history.py --report-candidates --all-threads
    uv run python scripts/clean_thread_history.py --apply --thread-id telegram:42
        --expected-registry-sha256 <sha256 из dry-run>
    uv run python scripts/clean_thread_history.py --ratify-registry
    uv run python scripts/clean_thread_history.py --ratify-registry
        --from-fixtures tests/golden/fixtures/history_thread_b6d3498e.json
    uv run python scripts/clean_thread_history.py --fixture-drill
        tests/golden/fixtures/history_thread_b6d3498e.json
    uv run python scripts/clean_thread_history.py --restore-thread artifacts/history-backup/x.json --restore-apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.application.services.history_sanitation import (
    ApplyRefusedError,
    HistorySanitationReport,
    HistorySanitationService,
    SanitationScan,
)
from palatium_ai.core.config import get_settings
from palatium_ai.core.exceptions import DatabaseUnavailableError
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.audit import get_audit_logger
from palatium_ai.domain.memory.ports import HistorySanitationStore
from palatium_ai.domain.memory.turns import DialogTurn
from palatium_ai.domain.policies.history_sanitation import (
    SanitationRegistry,
    ThreadSanitationPlan,
)
from palatium_ai.domain.policies.sanitation_candidates import CandidateReport
from palatium_ai.domain.ports.turn_state import TURN_STATE_CAS_UNDER_THREAD_LOCK
from palatium_ai.infrastructure.database.runtime import create_session_factory
from palatium_ai.infrastructure.memory.dialog_turn_store import PostgresDialogTurnStore
from palatium_ai.infrastructure.memory.history_fixture import (
    FixtureHistoryStore,
    load_history_fixture,
)
from palatium_ai.infrastructure.memory.sanitation_backup import (
    BackupTurn,
    SanitationBackup,
    read_sanitation_backup,
    restore_thread_from_backup,
    write_sanitation_backup,
)
from palatium_ai.infrastructure.retention.sanitation_backup_handler import (
    DEFAULT_SANITATION_BACKUP_DIR,
    assert_backup_dir_allowed,
    sanitation_backup_name,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from palatium_ai.core.config.database import DatabaseConfig

logger = get_logger(__name__)

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_REGISTRY = _ROOT / "scripts" / "history_sanitation_registry.json"
#: Outside the worktree on purpose: these files are verbatim user text, and a backup inside
#: ``artifacts/`` is one ``git add -A`` (or one OneDrive sync) away from publication. The
#: retention job rotates the same default (``sanitation_backup`` class).
_DEFAULT_BACKUP_DIR = DEFAULT_SANITATION_BACKUP_DIR

#: Audit-канал админской операции: тот же, что у retention-скриптов, — «кто стёр продовые
#: строки» ищется в одной цепочке, а не в двух.
_AUDIT_CONVERSATION_ID = "admin.history_sanitation"
_AUDIT_EVENT = "dialog_history.sanitized"

EXIT_SUCCESS: int = 0
EXIT_INVALID_CONFIG: int = 2
EXIT_RUNTIME_ERROR: int = 3

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Remove protocol markers, facts-as-user and test prompts from threads. Dry-run by default.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Only report what would be removed (default).",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Back up the removed turns, delete them, verify I4/I5 and roll back on violation.",
    )
    mode.add_argument(
        "--verify-clean",
        action="store_true",
        help=(
            "Rollout gate: exit 0 only if EVERY thread was scanned, nothing needs removal and "
            "no suspect was left. Run it after --apply and before enabling strict history reads."
        ),
    )
    mode.add_argument(
        "--report-candidates",
        action="store_true",
        help="Report uncovered suspicious turns by structural signature. Deletes nothing.",
    )
    mode.add_argument(
        "--restore-thread",
        type=Path,
        metavar="PATH",
        help="Restore one thread from a backup file and compare it byte-for-byte (dry-run unless --apply).",
    )
    mode.add_argument(
        "--restore-drill",
        action="store_true",
        help="Insert -> backup -> delete -> restore -> verify on a private synthetic thread.",
    )
    mode.add_argument(
        "--ratify-registry",
        action="store_true",
        help="Derive every registry entry state from the source (db or --from-fixtures). Exit 2 unless ratified.",
    )
    mode.add_argument(
        "--fixture-drill",
        type=Path,
        metavar="PATH",
        default=None,
        help=(
            "Run the whole sanitation path on an operator fixture (ratify=fixture_verified, plan, "
            "backup, delete, I4/I5, TurnState, idempotency, restore). Never touches prod."
        ),
    )
    parser.add_argument(
        "--thread-id",
        action="append",
        default=[],
        metavar="ID",
        help="Only this thread (repeatable). Omit to scan threads that still have turns.",
    )
    parser.add_argument(
        "--limit-threads",
        type=int,
        default=500,
        metavar="N",
        help="Maximum threads to scan when --thread-id is omitted (default: 500).",
    )
    parser.add_argument(
        "--all-threads",
        action="store_true",
        help="Scan every thread page by page (keyset cursor) instead of the first --limit-threads.",
    )
    parser.add_argument(
        "--resume-cursor",
        default=None,
        metavar="CURSOR",
        help="Continue a scan from the next_cursor printed by a previous run.",
    )
    parser.add_argument(
        "--max-threads",
        type=int,
        default=None,
        metavar="N",
        help="Hard cap for --all-threads (reports a resume cursor when it stops early).",
    )
    parser.add_argument(
        "--restore-apply",
        action="store_true",
        help="--restore-thread: actually write the rows back (default is a dry-run comparison).",
    )
    parser.add_argument(
        "--allow-mass-apply",
        action="store_true",
        help="Allow --apply without --thread-id. Refused by default: the canary is one thread.",
    )
    parser.add_argument(
        "--allow-truncated-scan",
        action="store_true",
        help="Allow --apply when the scan hit a limit. Refused by default: an incomplete plan is not a plan.",
    )
    parser.add_argument(
        "--expected-registry-sha256",
        default=None,
        metavar="SHA256",
        help=(
            "--apply: the registry_sha256 printed by the reviewed dry-run for this scope. "
            "Refused when absent or different: an apply nobody reviewed is not an apply."
        ),
    )
    parser.add_argument(
        "--from-fixtures",
        type=Path,
        default=None,
        metavar="PATH",
        help="--ratify-registry: verify against an operator fixture instead of the DB (never prod_ratified).",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=_DEFAULT_REGISTRY,
        metavar="PATH",
        help=f"Sanitation registry JSON (default: {_DEFAULT_REGISTRY}).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=_DEFAULT_BACKUP_DIR,
        metavar="PATH",
        help=(f"Where --apply writes the removed turns (default: {_DEFAULT_BACKUP_DIR}; must be outside the worktree/OneDrive)."),
    )
    parser.add_argument(
        "--allow-in-repo",
        action="store_true",
        help=(
            "Allow --backup-dir inside the git worktree or a OneDrive-synced folder. "
            "Refused by default: the file is verbatim user text."
        ),
    )
    return parser


def _load_registry(path: Path) -> SanitationRegistry:
    """Прочитать реестр. Ошибка разбора — конфиг невалиден (exit 2), а не «пустой реестр»."""
    raw = path.read_text(encoding="utf-8")
    return SanitationRegistry.model_validate_json(raw)


async def _audit_apply(report: HistorySanitationReport) -> None:
    """Audit-событие адресного удаления: только числа, без текста реплик."""
    await get_audit_logger().append_async(
        timestamp=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        conversation_id=_AUDIT_CONVERSATION_ID,
        event=_AUDIT_EVENT,
        metadata={
            "threads": str(report.threads_scanned),
            "removed": str(report.removed_count),
            "by_reason": json.dumps(report.by_reason, sort_keys=True),
            "rolled_back": str(sum(1 for thread in report.threads if thread.rolled_back)),
        },
    )


def _report_json(report: HistorySanitationReport) -> dict[str, Any]:
    data = report.model_dump(mode="json")
    data["complete"] = report.is_complete()
    return data


def _candidates_json(report: CandidateReport) -> dict[str, Any]:
    data = report.model_dump(mode="json")
    data["total"] = report.total
    data["complete"] = not report.truncated
    return data


async def _report_candidates(*, service: HistorySanitationService, args: argparse.Namespace) -> int:
    """``--report-candidates``: кто попадёт в санацию.

    Отдельная функция — чтобы имя ``report`` в ``_dispatch`` осталось за отчётом
    санации (mypy видит один тип на имя).
    """
    report = await service.report_candidates(
        thread_ids=tuple(args.thread_id),
        limit_threads=args.limit_threads,
        all_threads=args.all_threads,
        cursor=args.resume_cursor,
        max_threads=args.max_threads,
    )
    print(json.dumps(_candidates_json(report), ensure_ascii=False, indent=2))
    if report.truncated:
        print(
            "clean_thread_history: скан кандидатов неполон — продолжите с --resume-cursor",
            file=sys.stderr,
        )
    return EXIT_SUCCESS if not report.truncated else EXIT_RUNTIME_ERROR


def _target_label(db: DatabaseConfig) -> str:
    """Куда уйдёт следующий ``DELETE`` — без пароля.

    Audit-событие по SPEC-003 несёт только числа, поэтому отчёт прогона на одноразовой базе и
    на продовой базе побайтово одинаков. Одна строка в ``stderr`` — единственное место, где
    оператор (и ревьюер прогона) видит цель. Пароль сюда не попадает по построению: поле
    ``password`` не читается, а не «редактируется».
    """
    return f"{db.user}@{db.host}:{db.port}/{db.db} (schema={db.db_schema})"


async def _run(args: argparse.Namespace) -> int:
    registry = _load_registry(args.registry)
    settings = get_settings()
    # Before the engine exists: if the target is wrong (or unreachable), this line is what tells
    # the operator so. Logged to stderr, so the JSON report on stdout stays a stable contract.
    print(f"clean_thread_history: цель — {_target_label(settings.db)}", file=sys.stderr)
    engine: AsyncEngine | None = None
    try:
        # Внутри границы: сбой при построении движка — это «операция не выполнена» (3), а не
        # невалидный аргумент. Снаружи ``main`` ловит ``OSError`` как код 2, и автоматика
        # выкатки прочитала бы «база недоступна» как «поправь флаги».
        engine, session_factory = create_session_factory(settings)
        return await _dispatch(args, registry=registry, session_factory=session_factory)
    except (DatabaseUnavailableError, SQLAlchemyError, OSError) as exc:
        # Граница процесса: недоступная база/диск — это ошибка исполнения (3), а не
        # «невалидный конфиг» (2). Иначе автоматика выкатки читает «база лежит» как
        # «поправь аргументы» и повторяет прогон с теми же правами и тем же результатом.
        # Наружу идут тип и первые 300 символов: SQL параметризован, текста реплик здесь нет.
        print(
            f"clean_thread_history: операция не выполнена — {type(exc).__name__}: {str(exc)[:300]}",
            file=sys.stderr,
        )
        return EXIT_RUNTIME_ERROR
    finally:
        if engine is not None:
            await engine.dispose()


async def _dispatch(
    args: argparse.Namespace,
    *,
    registry: SanitationRegistry,
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    # Явная аннотация порта: mypy сверяет адаптер с контрактом санации на каждом прогоне,
    # и расхождение сигнатур ловится до выкатки, а не на первом `--apply`.
    store: HistorySanitationStore = PostgresDialogTurnStore(session_factory)
    service = HistorySanitationService(store=store, registry=registry)

    writes_backups = args.apply or args.fixture_drill is not None or args.restore_drill
    if writes_backups:
        # Refused before the first write: a backup is verbatim user text, and a file inside
        # the worktree can be published by a stray `git add -A` (or synced by OneDrive).
        try:
            assert_backup_dir_allowed(
                args.backup_dir,
                repo_root=_ROOT,
                allow_in_repo=args.allow_in_repo,
            )
        except ValueError as exc:
            print(f"clean_thread_history: {exc}", file=sys.stderr)
            return EXIT_INVALID_CONFIG

    if args.ratify_registry:
        return await _ratify(service=service, registry=registry, from_fixtures=args.from_fixtures)
    if args.fixture_drill is not None:
        return await _fixture_drill(path=args.fixture_drill, registry=registry, backup_dir=args.backup_dir)
    if args.restore_drill:
        return await _restore_drill(store=store, backup_dir=args.backup_dir, registry_path=args.registry)
    if args.restore_thread is not None:
        return await _restore_thread(store=store, path=args.restore_thread, apply=args.restore_apply)
    if args.report_candidates:
        return await _report_candidates(service=service, args=args)

    scan = await service.scan(
        thread_ids=tuple(args.thread_id),
        limit_threads=args.limit_threads,
        all_threads=args.all_threads,
        cursor=args.resume_cursor,
        max_threads=args.max_threads,
    )
    plans = scan.plans

    if args.verify_clean:
        # Гейт выкатки: «чисто» — это «просмотрено всё, удалять нечего и подозрений нет».
        # При упёршемся лимите ответ «не нашли» ничего не доказывает, поэтому код — ошибка.
        report = service.summarize(plans, scan=scan)
        payload = _report_json(report)
        payload["clean"] = scan.clean
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if scan.truncated:
            print(
                f"clean_thread_history: скан упёрся в --limit-threads {args.limit_threads}; "
                "чистоту доказать нельзя — увеличьте лимит или используйте --all-threads",
                file=sys.stderr,
            )
        return EXIT_SUCCESS if scan.clean else EXIT_RUNTIME_ERROR

    if args.apply:
        refusal = _apply_refusal(args, scan)
        if refusal is not None:
            print(f"clean_thread_history: {refusal}", file=sys.stderr)
            return EXIT_INVALID_CONFIG
        ratification = await service.ratify_database()
        # Предусловия проверяются до бэкапа и до первого DELETE: отказ не должен оставлять
        # файл, который выглядит как «прогон начался».
        refusals = await service.apply_refusals(
            plans,
            ratification=ratification,
            expected_registry_sha256=args.expected_registry_sha256 or "",
            r1_closed=TURN_STATE_CAS_UNDER_THREAD_LOCK,
        )
        if refusals:
            print(
                "clean_thread_history: --apply отклонён — " + "; ".join(refusals),
                file=sys.stderr,
            )
            return EXIT_INVALID_CONFIG
        backups = await _write_and_read_backups(
            store,
            plans,
            backup_dir=args.backup_dir,
            registry_path=args.registry,
        )
        try:
            report = await service.apply(
                plans,
                ratification=ratification,
                expected_registry_sha256=args.expected_registry_sha256 or "",
                scan=scan,
                backups=backups,
                r1_closed=TURN_STATE_CAS_UNDER_THREAD_LOCK,
            )
        except ApplyRefusedError as exc:
            print("clean_thread_history: --apply отклонён — " + "; ".join(exc.reasons), file=sys.stderr)
            return EXIT_INVALID_CONFIG
        await _audit_apply(report)
        print(json.dumps(_report_json(report), ensure_ascii=False, indent=2))
        return EXIT_SUCCESS if report.is_complete() else EXIT_RUNTIME_ERROR

    ratification = await service.ratify_database()
    report = service.summarize(plans, scan=scan, ratification=ratification)
    print(json.dumps(_report_json(report), ensure_ascii=False, indent=2))
    return EXIT_SUCCESS if report.is_complete() else EXIT_RUNTIME_ERROR


def _apply_refusal(args: argparse.Namespace, scan: SanitationScan) -> str | None:
    """Почему ``--apply`` сейчас запрещён. ``None`` — можно.

    Два запрета не украшение: канарейка — один тред по команде человека, а план, построенный
    на неполном скане, удаляет то, что успели увидеть, и молчит о том, что не увидели.
    """
    if not args.thread_id and not args.allow_mass_apply:
        return "--apply без --thread-id запрещён: канарейка — один тред. Для массового прогона нужен явный --allow-mass-apply."
    if scan.truncated and not args.allow_truncated_scan:
        return (
            "план построен на неполном скане (--limit-threads/--max-threads); "
            "удаление по неполному плану запрещено — используйте --thread-id, --all-threads "
            "или явный --allow-truncated-scan"
        )
    if scan.suspects and not args.thread_id:
        return "в плане есть неразрешённые совпадения (suspects); разберите их по --thread-id"
    return None


async def _write_and_read_backups(
    store: HistorySanitationStore,
    plans: Sequence[ThreadSanitationPlan],
    *,
    backup_dir: Path,
    registry_path: Path,
) -> dict[str, SanitationBackup]:
    """Записать бэкап **до** удаления и прочитать его обратно: откат идёт из файла.

    В файл кладётся полный тред до удаления (``snapshot``), а не только план: откат обязан
    вернуть и строку, которую каскад/триггер задел вне плана. Снимок читается до первого
    ``DELETE`` — после него восстанавливать нечего.
    """
    if not plans:
        return {}
    snapshots = {plan.thread_id: await store.list_turns(thread_id=plan.thread_id) for plan in plans}
    written = await asyncio.to_thread(
        write_sanitation_backup,
        plans,
        backup_dir=backup_dir,
        registry_path=registry_path,
        snapshots=snapshots,
    )
    logger.info("history_sanitation.backup_written", files=len(written), threads=len(plans))
    loaded: dict[str, SanitationBackup] = {}
    for path in written:
        backup = await asyncio.to_thread(read_sanitation_backup, path)
        loaded[backup.thread_id] = backup
    return loaded


def _ratification_json(ratification: Any) -> dict[str, Any]:
    """Отчёт ратификации: состояние, заявленный и наблюдённый хеши, число строк, provenance."""
    return {
        "source": ratification.source,
        "entries": [
            {
                "state": entry.state,
                "reason": entry.reason,
                "unit": entry.unit,
                "claim_sha256": entry.claim_sha256,
                "observed_sha256": list(entry.observed_sha256),
                "db_rows": entry.db_rows,
                "fixture_rows": entry.fixture_rows,
                "source": entry.source,
            }
            for entry in ratification.entries
        ],
        "states": ratification.by_state(),
        "prod_ratified": ratification.prod_ratified,
        "fixture_verified": ratification.fixture_verified,
    }


async def _ratify(
    *,
    service: HistorySanitationService,
    registry: SanitationRegistry,
    from_fixtures: Path | None,
) -> int:
    """Состояние каждой записи — из источника, а не из заявления файла.

    ``proposed`` (ноль строк) и ``drift_detected`` (хеши разошлись) — это код 2: ратификацией
    они не являются. ``fixture_verified`` — код 0 только в режиме ``--from-fixtures``: фикстура
    доказывает фикстуру и **никогда** не открывает ``--apply`` на проде.
    """
    if from_fixtures is not None:
        fixture = await asyncio.to_thread(load_history_fixture, from_fixtures)
        ratification = service.ratify_turns(fixture.to_turns(), source="fixtures")
    else:
        ratification = await service.ratify_database()
    payload = _ratification_json(ratification)
    payload["marker_present"] = registry.marker is not None
    payload["ratified"] = ratification.prod_ratified if from_fixtures is None else ratification.fixture_verified
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if registry.marker is None:
        print("clean_thread_history: в реестре нет правила маркера", file=sys.stderr)
        return EXIT_INVALID_CONFIG
    required = "prod_ratified" if from_fixtures is None else "fixture_verified"
    unratified = [entry for entry in ratification.entries if entry.state != required]
    if unratified:
        counts = ratification.by_state()
        print(
            "clean_thread_history: реестр не ратифицирован — "
            + ", ".join(f"{state}={count}" for state, count in counts.items() if count)
            + ". proposed — нет строк в источнике; drift_detected — хеш разошёлся. "
            "Удаление по таким записям запрещено.",
            file=sys.stderr,
        )
        return EXIT_INVALID_CONFIG
    return EXIT_SUCCESS


async def _fixture_drill(*, path: Path, registry: SanitationRegistry, backup_dir: Path) -> int:
    """Весь путь санации на фикстуре: без прода и без ``prod_ratified``.

    Проверяются шесть фактов: записи ``fixture_verified``; пара удаляется целиком (I5);
    после ``apply`` I4/I5 зелёные и ``sessions.context`` не изменился; бэкап читается обратно;
    повторный скан не находит плана (идемпотентность); restore возвращает тред байт-в-байт.
    """
    fixture = await asyncio.to_thread(load_history_fixture, path)
    store = FixtureHistoryStore(fixture)
    service = HistorySanitationService(store=store, registry=registry)
    ratification = service.ratify_turns(fixture.to_turns(), source="fixtures")
    scan = await service.scan(thread_ids=(fixture.thread_id,))
    plans = scan.plans
    dry_run = service.summarize(plans, scan=scan, ratification=ratification)
    backups = await _write_and_read_backups(
        store,
        plans,
        backup_dir=backup_dir,
        registry_path=path,
    )
    applied = await service.apply(
        plans,
        ratification=ratification,
        expected_registry_sha256=dry_run.registry_sha256 or "",
        scan=scan,
        backups=backups,
    )
    rescan = await service.scan(thread_ids=(fixture.thread_id,))
    idempotent = rescan.plans == () and rescan.suspects == ()
    restored = True
    if backups:
        backup = next(iter(backups.values()))
        result = await restore_thread_from_backup(store, backup, dry_run=False)
        restored = result.verified
    payload = {
        "drill": "fixture",
        "fixture": str(path),
        "thread_id": fixture.thread_id,
        "registry": _ratification_json(ratification),
        "dry_run": _report_json(dry_run),
        "applied": _report_json(applied),
        "idempotent": idempotent,
        "restore_verified": restored,
        "ok": (ratification.fixture_verified and dry_run.removed_count > 0 and applied.is_complete() and idempotent and restored),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return EXIT_SUCCESS if payload["ok"] else EXIT_RUNTIME_ERROR


async def _restore_thread(*, store: HistorySanitationStore, path: Path, apply: bool) -> int:
    """Восстановить один тред из файла бэкапа и сверить его с файлом."""
    backup = read_sanitation_backup(path)
    result = await restore_thread_from_backup(store, backup, dry_run=not apply)
    print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    if apply:
        return EXIT_SUCCESS if result.verified else EXIT_RUNTIME_ERROR
    # Dry-run: успех — «восстанавливать нечего» либо «восстановление пройдёт».
    return EXIT_SUCCESS if not result.mismatches else EXIT_RUNTIME_ERROR


async def _restore_drill(*, store: HistorySanitationStore, backup_dir: Path, registry_path: Path) -> int:
    """Полный цикл восстановления на приватном синтетическом треде.

    Тред создаётся этим прогоном (``sanitation-drill-<uuid>``) и удаляется в ``finally``.
    Никакие существующие строки не читаются и не меняются: drill доказывает механику,
    а не трогает чужие данные. Если восстановление не сошлось, тред всё равно убирается,
    а код возврата — ошибка: «бэкап есть» без проверки восстановления не считается.
    """
    thread_id = f"sanitation-drill-{uuid4().hex[:12]}"
    now = datetime.now(UTC)
    rows = (
        DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role="user",
            content="restore drill: синтетическая реплика 1",
            payload={"attachment_ids": [str(uuid4())]},
            task_id="drill",
            seq=0,
            created_at=now,
        ),
        DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role="assistant",
            content="restore drill: синтетический ответ 1",
            seq=1,
            created_at=now,
        ),
        DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role="user",
            content="restore drill: синтетическая реплика 2",
            seq=2,
            created_at=now,
        ),
    )
    drill_path = backup_dir / sanitation_backup_name(
        now=datetime.now(UTC),
        index=0,
        thread_id=f"restore-drill-{thread_id}",
    )
    try:
        await store.insert_turns(thread_id=thread_id, turns=rows)
        backup = SanitationBackup(
            thread_id=thread_id,
            registry=str(registry_path),
            turns=tuple(
                BackupTurn(
                    id=turn.id,
                    seq=turn.seq,
                    role=turn.role,
                    created_at=turn.created_at,
                    reason="restore_drill",
                    chars=len(turn.content),
                    content=turn.content,
                    payload=turn.payload,
                    task_id=turn.task_id,
                )
                for turn in rows
            ),
            # Тот же формат, что у --apply: drill проверяет реальный бэкап, а не упрощённый.
            snapshot=tuple(
                BackupTurn(
                    id=turn.id,
                    seq=turn.seq,
                    role=turn.role,
                    created_at=turn.created_at,
                    content=turn.content,
                    payload=turn.payload,
                    task_id=turn.task_id,
                )
                for turn in rows
            ),
        )
        await asyncio.to_thread(backup_dir.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(drill_path.write_text, backup.model_dump_json(indent=2), encoding="utf-8")
        read_back = await asyncio.to_thread(read_sanitation_backup, drill_path)
        await store.delete_turns(thread_id=thread_id, turn_ids=tuple(turn.id for turn in rows if turn.id is not None))
        result = await restore_thread_from_backup(store, read_back, dry_run=False)
        payload = {
            "drill": "restore",
            "backup_file": str(drill_path),
            "result": result.model_dump(mode="json"),
            "verified": result.verified,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if not result.verified:
            return EXIT_RUNTIME_ERROR
        return EXIT_SUCCESS
    finally:
        # Убрать за собой: тред приватный, но «мусор в проде» — тоже дефект.
        await store.delete_turns(thread_id=thread_id, turn_ids=tuple(turn.id for turn in rows if turn.id is not None))


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (ValidationError, OSError, ValueError, json.JSONDecodeError) as exc:
        # Граница процесса: конфиг/реестр/неполный план — оператору нужен код возврата и
        # причина, а не трейсбек. Текст реплик сюда не попадает по построению.
        print(f"clean_thread_history: {exc}", file=sys.stderr)
        return EXIT_INVALID_CONFIG


if __name__ == "__main__":
    raise SystemExit(main())
