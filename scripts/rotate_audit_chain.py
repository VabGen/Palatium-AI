#!/usr/bin/env python
"""Ротация горячего аудит-журнала в холодный файл (040, ADR 0002).

Что делает (и чего не делает)
-----------------------------
Уносит **префикс** цепочки старше ``RETENTION_AUDIT_HOT_DAYS`` в отдельный холодный файл и
переписывает горячий файл: запись-шов ``audit_chain.rotated`` (со ссылкой на холодный хвост) +
всё, что осталось в окне. Ничего не удаляется: холодный файл хранится по сроку 7 лет (040), а
retention-политика класса ``audit_chain`` — ``report_only``.

Порядок защиты:
1. горячая цепочка проверяется целиком; повреждённую не ротируют (иначе повреждение «уедет»
   в холодный файл и исчезнет из ежедневной проверки);
2. по умолчанию — dry-run: печатает план и выходит, файлы не трогает;
3. при ``--apply`` холодный файл пишется и ``fsync``-ится **до** замены горячего, и оба файла
   проверяются после; отчёт печатается всегда, включая ошибки проверки.

Usage
-----
    uv run python scripts/rotate_audit_chain.py --dry-run
    uv run python scripts/rotate_audit_chain.py --apply
    uv run python scripts/rotate_audit_chain.py --apply --keep-days 30 --cold-dir /var/log/palatium/cold
    uv run python scripts/rotate_audit_chain.py --list-cold
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from palatium_ai.core.config import get_settings
from palatium_ai.core.observability.audit import chain_lock
from palatium_ai.core.observability.audit_rotation import (
    AuditRotationRefusedError,
    RotationReport,
    apply_rotation,
    cold_file_name,
    cold_files_report,
    plan_rotation,
)

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_HOT = _ROOT / ".cursor" / "logs" / "audit-chain.log"

EXIT_SUCCESS: int = 0
EXIT_INVALID_CONFIG: int = 2
EXIT_ROTATION_FAILED: int = 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rotate the hot audit chain into a cold file (dry-run by default).",
    )
    parser.add_argument(
        "--hot",
        type=Path,
        default=_DEFAULT_HOT,
        metavar="PATH",
        help=f"Hot chain path (default: AUDIT_LOG_FILE or {_DEFAULT_HOT}).",
    )
    parser.add_argument(
        "--cold-dir",
        type=Path,
        default=None,
        metavar="PATH",
        help="Cold archive directory (default: <hot dir>/archive).",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=None,
        metavar="N",
        help="Hot window in days (default: RETENTION_AUDIT_HOT_DAYS).",
    )
    parser.add_argument(
        "--cold-retention-years",
        type=int,
        default=7,
        metavar="N",
        help="Report-only: cold files older than this are flagged (default: 7, per 040).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Plan only, write nothing (default).")
    mode.add_argument("--apply", action="store_true", help="Move the prefix into the cold file.")
    mode.add_argument("--list-cold", action="store_true", help="Report cold files and exit.")
    return parser


def _resolve_hot(path: Path) -> Path:
    """Явный ``--hot`` важнее всего; иначе ``AUDIT_LOG_FILE``; иначе дефолт репозитория."""
    if path != _DEFAULT_HOT:
        return path
    configured = os.getenv("AUDIT_LOG_FILE", "").strip()
    return Path(configured) if configured else path


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    hot = _resolve_hot(args.hot)
    cold_dir = args.cold_dir or hot.parent / "archive"
    keep_days = args.keep_days or settings.retention.audit_hot_days

    if args.list_cold:
        inventory = cold_files_report(cold_dir, retention_years=args.cold_retention_years)
        print(json.dumps({"cold_dir": str(cold_dir), "files": inventory}, ensure_ascii=False, indent=2))
        return EXIT_SUCCESS

    if keep_days < 1:
        print(f"rotate_audit_chain: --keep-days должен быть ≥ 1, получено {keep_days}", file=sys.stderr)
        return EXIT_INVALID_CONFIG

    now = datetime.now(UTC)
    report: RotationReport | None = None
    try:
        # План под локом: между планированием и применением цепочка не должна измениться,
        # иначе граница считается по одной версии файла, а режется другая.
        with chain_lock(hot):
            plan = plan_rotation(
                hot,
                cold_path=cold_dir / cold_file_name(now),
                keep_days=keep_days,
                now=now,
            )
            # Лок уже взят выше: apply не берёт его повторно (на Windows повторный захват
            # из того же процесса — это таймаут, то есть взаимоблокировка).
            report = apply_rotation(plan, lock=False) if args.apply else None
    except AuditRotationRefusedError as exc:
        print(f"rotate_audit_chain: отказано — {exc}", file=sys.stderr)
        return EXIT_ROTATION_FAILED

    if report is None:
        payload = {"applied": False, **plan.as_report()}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_SUCCESS

    print(json.dumps(report.as_report(), ensure_ascii=False, indent=2))
    return EXIT_SUCCESS if report.ok else EXIT_ROTATION_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
