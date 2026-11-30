# src/palatium_ai/core/observability/audit_rotation.py

"""Горячий/холодный аудит: ротация префикса цепочки без потери ни одной записи (040).

Зачем ротация, если цепочка append-only: файл растёт монотонно (на 2026-11-19 — 21 МБ), и
каждая сверка читает его целиком. ``RETENTION_AUDIT_HOT_DAYS`` (default 90) — окно, за
которым записи уезжают в холодный файл. Ротация **не удаляет** и **не переписывает** ничего:
префикс переносится в отдельный файл байт-в-байт, суффикс остаётся в горячем файле байт-в-байт.
Retention-политика (``domain/policies/retention.py``) для класса ``audit_chain`` —
``report_only``: удаление холодных файлов — операция ops по сроку хранения (7 лет, 040).

Почему шов не пишется отдельной записью. Любая вставленная запись меняет ``previous_hash``
следующей, то есть требует переписать её хэш и каскадом — все последующие. Переписанная
запись перестаёт быть уликой. Поэтому граница вообще не трогает данные: первая запись
горячего файла уже ссылается на последнюю запись холодного (так построена цепочка), и это
доказывает стык. Проверка: ``verify_chain(anchor=<cold last hash>)``; CLI —
``scripts/verify_audit_chain.py --anchor-file <cold>``.

Горячий файл всегда сохраняет **последнюю** запись: пустой файл означал бы, что следующая
запись начнётся с ``genesis`` и стык с холодным потеряется.

Порядок, который нельзя менять:

1. проверить горячую цепочку целиком — повреждённую цепочку не ротируют (иначе повреждение
   переедет в холодный файл и «исчезнет» из ежедневной проверки);
2. посчитать план (dry-run ничего не пишет);
3. записать и ``fsync`` холодный файл **до** перезаписи горячего: падение между шагами
   оставляет надмножество записей на диске, а не потерянный префикс;
4. атомарно заменить горячий файл (``Path.replace``), затем проверить **оба** файла.
"""

from __future__ import annotations

import json
import os

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from palatium_ai.core.exceptions import PalatiumError
from palatium_ai.core.observability.audit import GENESIS_HASH, AuditChainLogger, chain_lock

_TS_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
#: Имя холодного файла: ``audit-chain.<момент ротации>.cold.log``.
_COLD_GLOB: Final[str] = "audit-chain.*.cold.log"


class AuditRotationRefusedError(PalatiumError):
    """Ротация не выполнена; причина — в сообщении, файлы не изменены."""


@dataclass(frozen=True, slots=True)
class RotationPlan:
    """Что уедет в холод: только числа и пути, без текста записей."""

    hot_path: Path
    cold_path: Path
    hot_records: int
    rotate_records: int
    keep_records: int
    #: ``current_hash`` последней холодной записи — якорь для проверки нового горячего файла.
    anchor_hash: str | None
    cutoff: datetime
    reason: str

    @property
    def needed(self) -> bool:
        return self.rotate_records > 0

    def as_report(self) -> dict[str, object]:
        return {
            "hot": str(self.hot_path),
            "cold": str(self.cold_path),
            "hot_records": self.hot_records,
            "rotate_records": self.rotate_records,
            "keep_records": self.keep_records,
            "anchor_hash": self.anchor_hash,
            "cutoff": self.cutoff.strftime(_TS_FORMAT),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RotationReport:
    """Итог применения: числа, пути и результат проверки обоих файлов."""

    plan: RotationPlan
    applied: bool
    cold_bytes: int
    cold_errors: tuple[str, ...]
    hot_errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.cold_errors and not self.hot_errors

    def as_report(self) -> dict[str, object]:
        data = self.plan.as_report()
        data["applied"] = self.applied
        data["cold_bytes"] = self.cold_bytes
        data["cold_errors"] = list(self.cold_errors)
        data["hot_errors"] = list(self.hot_errors)
        return data


def cold_file_name(now: datetime) -> str:
    """Имя холодного файла фиксирует момент ротации: перезаписи существующего не бывает."""
    return f"audit-chain.{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}.cold.log"


def plan_rotation(
    hot_path: Path,
    *,
    cold_path: Path,
    keep_days: int,
    now: datetime | None = None,
    anchor: str | None = None,
) -> RotationPlan:
    """Посчитать, сколько записей старше окна можно унести, не разрывая цепочку.

    Ротируется **префикс**: как только встретилась запись не старше cutoff (или запись с
    нечитаемым timestamp), граница останавливается. Иначе в горячем файле остались бы
    «дыры» — записи новее удалённых, но стоящие раньше них по файлу, — и порядок перестал
    бы соответствовать времени.

    ``anchor`` — ожидаемый ``previous_hash`` первой записи. Он нужен для уже ротированного
    файла: проверка от ``genesis`` на нём иначе покажет «chain break» на первой строке.
    Без ``anchor`` проверка идёт от того ``previous_hash``, который записан в первой записи:
    это ловит любую порчу/подмену внутри файла, а стык с холодным файлом проверяет
    ``verify_audit_chain.py --anchor-file`` (внешний якорь сильнее самомаркировки).
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    if keep_days < 1:
        raise AuditRotationRefusedError(f"keep_days должен быть ≥ 1, получено {keep_days}")
    cutoff = moment - timedelta(days=keep_days)

    lines = _read_lines(hot_path)
    chain_anchor = anchor if anchor is not None else _first_previous_hash(lines)
    errors = AuditChainLogger(file_path=hot_path).verify_chain(anchor=chain_anchor)
    if errors:
        raise AuditRotationRefusedError(
            f"горячая цепочка не прошла проверку — ротация запрещена ({len(errors)} ошибок, первая: {errors[0]})"
        )

    if not lines:
        return RotationPlan(hot_path, cold_path, 0, 0, 0, None, cutoff, "empty")

    # Горячий файл всегда сохраняет **последнюю** запись (см. модульный docstring), поэтому
    # ротация требует минимум две записи.
    rotate = min(_prefix_length(lines, cutoff), len(lines) - 1)
    if rotate == 0:
        reason = "nothing_to_rotate" if len(lines) > 1 else "single_record"
        return RotationPlan(hot_path, cold_path, len(lines), 0, len(lines), None, cutoff, reason)

    if cold_path.exists():
        # Дописывать в чужой холодный файл нельзя: там уже другая граница цепочки, и
        # верификатор увидел бы два genesis в одном файле.
        raise AuditRotationRefusedError(f"холодный файл уже существует: {cold_path}")

    return RotationPlan(
        hot_path=hot_path,
        cold_path=cold_path,
        hot_records=len(lines),
        rotate_records=rotate,
        keep_records=len(lines) - rotate,
        anchor_hash=_record_hash(lines[rotate - 1]),
        cutoff=cutoff,
        reason="rotate",
    )


def apply_rotation(plan: RotationPlan, *, lock: bool = True) -> RotationReport:
    """Выполнить план: холодный файл → fsync → атомарная замена горячего → проверка обоих.

    Весь блок идёт под **тем же** межпроцессным локом, что и ``append``: иначе хук успел бы
    дописать запись между чтением горячего файла и ``replace``, и запись исчезла бы, хотя
    ``append`` вернул успех. ``lock=False`` — вызывающий уже держит лок (CLI берёт его на всё
    время «план → применение», чтобы граница считалась по той же версии файла, которую режем).
    """
    if not plan.needed:
        return RotationReport(plan, applied=False, cold_bytes=0, cold_errors=(), hot_errors=())

    if plan.hot_path.resolve() == plan.cold_path.resolve():
        raise AuditRotationRefusedError("горячий и холодный пути совпадают")
    anchor = plan.anchor_hash
    if anchor is None:
        raise AuditRotationRefusedError("план ротации без якоря холодного файла")

    if lock:
        with chain_lock(plan.hot_path):
            _apply_locked(plan)
    else:
        _apply_locked(plan)

    # Проверка: холодный — от genesis, горячий — от последней холодной записи.
    cold_errors = tuple(AuditChainLogger(file_path=plan.cold_path).verify_chain())
    hot_errors = tuple(AuditChainLogger(file_path=plan.hot_path).verify_chain(anchor=anchor))
    return RotationReport(
        plan=plan,
        applied=True,
        cold_bytes=plan.cold_path.stat().st_size,
        cold_errors=cold_errors,
        hot_errors=hot_errors,
    )


def _apply_locked(plan: RotationPlan) -> None:
    """Запись холодного файла и замена горячего. Вызывающий держит ``chain_lock``."""
    lines = _read_lines(plan.hot_path)
    if len(lines) != plan.hot_records:
        raise AuditRotationRefusedError("горячая цепочка изменилась после планирования; пересчитайте план")
    if plan.anchor_hash is None:
        raise AuditRotationRefusedError("план ротации без якоря холодного файла")
    if plan.cold_path.exists():
        raise AuditRotationRefusedError(f"холодный файл уже существует: {plan.cold_path}")

    prefix = lines[: plan.rotate_records]
    suffix = lines[plan.rotate_records :]
    if not suffix:
        raise AuditRotationRefusedError("план оставил пустой горячий файл; стык потерялся бы")

    # 1. Холодный файл: префикс байт-в-байт. Он проверяем от genesis, поэтому и есть
    #    доказательство, что ничего не переписано по дороге.
    plan.cold_path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(plan.cold_path, "".join(line + "\n" for line in prefix))

    # 2. Горячий файл: суффикс байт-в-байт. Первая запись уже ссылается на прежний хвост
    #    (теперь — последняя запись холодного файла), поэтому стык проверяется якорем.
    _write_atomic(plan.hot_path, "".join(line + "\n" for line in suffix))


def cold_files_report(cold_dir: Path, *, now: datetime | None = None, retention_years: int = 7) -> list[dict[str, object]]:
    """Инвентарь холодных файлов: возраст и размер, флаг «за сроком хранения» (report_only).

    Удаление — операция ops (040: 7 лет): приложение только измеряет, чтобы «просроченные»
    файлы не удалялись молча и не хранились вечно незамеченными. Возраст берётся из имени
    файла: mtime меняется при копировании и превратил бы семилетний файл в «свежий».
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    if not cold_dir.is_dir():
        return []
    report: list[dict[str, object]] = []
    for path in sorted(cold_dir.glob(_COLD_GLOB)):
        stat = path.stat()
        rotated_at = _rotation_moment(path)
        age_days = (moment - rotated_at).days if rotated_at is not None else None
        report.append(
            {
                "file": str(path),
                "bytes": stat.st_size,
                "rotated_at": rotated_at.strftime(_TS_FORMAT) if rotated_at is not None else None,
                "age_days": age_days,
                "past_retention": age_days is not None and age_days > retention_years * 365,
            }
        )
    return report


def _rotation_moment(path: Path) -> datetime | None:
    """``audit-chain.<YYYYMMDDTHHMMSSZ>.cold.log`` → момент ротации (``None`` — имя чужое)."""
    stem = path.name.removeprefix("audit-chain.").removesuffix(".cold.log")
    try:
        return datetime.strptime(stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _read_lines(path: Path) -> list[str]:
    """Непустые строки файла. Отсутствующий файл — пустая цепочка (genesis)."""
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as handle:
        return [line.rstrip("\n") for line in handle if line.strip()]


def _prefix_length(lines: Sequence[str], cutoff: datetime) -> int:
    """Длина префикса строго старше cutoff. Первая «не старше» запись останавливает счёт."""
    for index, line in enumerate(lines):
        timestamp = _record_timestamp(line)
        if timestamp is None or timestamp >= cutoff:
            return index
    return len(lines)


def _record_hash(line: str) -> str:
    try:
        record = json.loads(line)
    except json.JSONDecodeError as exc:  # цепочка уже проверена, но fail-closed дешевле
        raise AuditRotationRefusedError("последняя переносимая запись не парсится") from exc
    if not isinstance(record, dict):
        raise AuditRotationRefusedError("последняя переносимая запись — не объект")
    current = record.get("current_hash")
    if not isinstance(current, str) or not current.strip():
        raise AuditRotationRefusedError("последняя переносимая запись без current_hash")
    return current


def _first_previous_hash(lines: Sequence[str]) -> str:
    """``previous_hash`` первой записи — точка, с которой файл можно проверить.

    Пустой файл — ``genesis``; запись без поля — тоже ``genesis``: тогда ``verify_chain``
    сообщит «chain break» на первой строке, и ротация откажется (fail-closed).
    """
    if not lines:
        return GENESIS_HASH
    try:
        record = json.loads(lines[0])
    except json.JSONDecodeError:
        return GENESIS_HASH
    if not isinstance(record, dict):
        return GENESIS_HASH
    previous = record.get("previous_hash")
    return previous if isinstance(previous, str) and previous.strip() else GENESIS_HASH


def _record_timestamp(line: str) -> datetime | None:
    """Момент записи; ``None`` — timestamp нечитаем, и такую запись не ротируют."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(record, dict):
        return None
    raw = record.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _write_atomic(path: Path, content: str) -> None:
    """Записать файл и ``fsync`` до переименования: падение не оставляет полуфайл."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


__all__ = [
    "AuditRotationRefusedError",
    "RotationPlan",
    "RotationReport",
    "apply_rotation",
    "cold_file_name",
    "cold_files_report",
    "plan_rotation",
]
