# src/palatium_ai/infrastructure/memory/sanitation_backup.py

"""Бэкап удаляемых реплик и восстановление треда из него (SPEC-003 §11 Q1).

Бэкап обязан быть записан **до** первого ``DELETE``: после удаления текст реплики взять
неоткуда, а «отчёт по числам» его не восстанавливает. Поэтому запись файла — отдельный шаг,
который вызывающий делает между планом и применением.

Файл — это строка треда целиком, а не только текст: ``id``, ``seq``, ``role``, ``payload``,
``task_id`` и ``created_at`` входят в бэкап. Иначе восстановление вернуло бы текст без ссылок
на вложения, и «сверить» означало бы сверить не то, что было. Восстановление идемпотентно по
``id``: повторный прогон не перезаписывает уже возвращённую строку.

Кто пишет: CLI (``--apply``) и restore-drill. Кто читает: авто-откат после неудачной проверки
I4/I5 и ``--restore-thread``. Решение «что удалять» здесь не принимается — оно уже принято
доменной политикой.
"""

from __future__ import annotations

import json

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from palatium_ai.domain.memory.turns import DialogRole, DialogTurn
from palatium_ai.domain.policies.history_sanitation import ThreadSanitationPlan
from palatium_ai.infrastructure.retention.sanitation_backup_handler import sanitation_backup_name

if TYPE_CHECKING:
    from palatium_ai.domain.memory.ports import HistorySanitationStore


class BackupTurn(BaseModel):
    """Одна реплика бэкапа — полная строка, пригодная для вставки обратно."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    id: UUID | None = None
    seq: int = Field(ge=0)
    role: DialogRole
    created_at: datetime | None = None
    reason: str = ""
    unit: str = ""
    chars: int = Field(default=0, ge=0)
    content: str = Field(min_length=1)
    payload: dict[str, Any] | None = None
    task_id: str | None = None

    def to_turn(self, *, thread_id: str) -> DialogTurn:
        return DialogTurn(
            id=self.id,
            thread_id=thread_id,
            role=self.role,
            content=self.content,
            payload=self.payload,
            task_id=self.task_id,
            seq=self.seq,
            created_at=self.created_at,
        )


class SanitationBackup(BaseModel):
    """Прочитанный файл бэкапа: тред, снимок целиком и реплики плана.

    ``snapshot`` — **весь** тред до удаления, а не только запланированные строки. Только он
    позволяет откатить тред, если ``DELETE`` задел лишнее (каскад, чужой триггер, ошибка в
    списке id): строк, которых нет в файле, восстановить нечем. ``turns`` — что именно удаляем
    (для отчёта и аудита). Файлы старого формата без ``snapshot`` восстанавливаются по
    ``turns`` — это слабее, но лучше, чем ничего.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    thread_id: str = Field(min_length=1, max_length=128)
    registry: str = ""
    turns: tuple[BackupTurn, ...]
    snapshot: tuple[BackupTurn, ...] = ()

    def restore_turns(self) -> tuple[DialogTurn, ...]:
        """Строки, которые нужно вернуть: полный снимок, иначе — только план."""
        rows = self.snapshot or self.turns
        return tuple(turn.to_turn(thread_id=self.thread_id) for turn in rows)

    def turns_by_id(self) -> dict[UUID, BackupTurn]:
        rows = self.snapshot or self.turns
        return {turn.id: turn for turn in rows if turn.id is not None}


class RestoreMismatch(BaseModel):
    """Расхождение восстановленного треда с бэкапом (байт-в-байт по полям строки)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_id: UUID
    field: str
    expected: str
    actual: str


class RestoreResult(BaseModel):
    """Итог восстановления: сколько вставлено, что не совпало, чем это проверено."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str
    dry_run: bool
    planned_count: int = Field(ge=0)
    restored_count: int = Field(ge=0)
    already_present: tuple[UUID, ...] = ()
    missing_after: tuple[UUID, ...] = ()
    mismatches: tuple[RestoreMismatch, ...] = ()
    #: Оставшиеся реплики, которых не было в бэкапе (дописаны после удаления).
    extra_ids: tuple[UUID, ...] = ()

    @property
    def verified(self) -> bool:
        """Восстановление доказано: все строки бэкапа на месте и совпадают."""
        return not self.missing_after and not self.mismatches and not self.dry_run


def write_sanitation_backup(
    plans: Sequence[ThreadSanitationPlan],
    *,
    backup_dir: Path,
    registry_path: Path,
    now: datetime | None = None,
    snapshots: Mapping[str, Sequence[DialogTurn]] | None = None,
) -> tuple[Path, ...]:
    """Записать по файлу на каждый непустой план; вернуть пути в порядке планов.

    ``snapshots`` — полный тред до удаления. Без него файл содержит только план, и откат
    после каскадного удаления восстановит лишь запланированные строки. CLI обязан передать
    снимок; ``None`` оставлен для тестов и старых вызовов.
    """
    if not plans:
        return ()
    backup_dir.mkdir(parents=True, exist_ok=True)
    written_at = now or datetime.now(UTC)
    written: list[Path] = []
    for index, plan in enumerate(plans):
        # One name format for the writer and the retention sweeper: a file the sweeper
        # cannot parse is a file it will never delete (it is left for a human).
        target = backup_dir / sanitation_backup_name(now=written_at, index=index, thread_id=plan.thread_id)
        snapshot = (snapshots or {}).get(plan.thread_id, ())
        target.write_text(
            _payload_json(plan, registry_path=registry_path, snapshot=snapshot),
            encoding="utf-8",
        )
        written.append(target)
    return tuple(written)


def read_sanitation_backup(path: Path) -> SanitationBackup:
    """Прочитать файл бэкапа. Битый файл — ошибка, а не «пустой бэкап»."""
    raw = path.read_text(encoding="utf-8")
    try:
        return SanitationBackup.model_validate_json(raw)
    except ValidationError as exc:
        msg = f"бэкап санации {path.name}: не разобран ({exc.error_count()} ошибок)"
        raise ValueError(msg) from exc


async def restore_thread_from_backup(
    store: HistorySanitationStore,
    backup: SanitationBackup,
    *,
    dry_run: bool,
) -> RestoreResult:
    """Вернуть реплики из бэкапа и сверить тред с ним (restore-drill и авто-откат).

    ``dry_run`` ничего не пишет и отвечает на вопрос «чего не хватает», а не «восстановлено ли».
    Запись идёт через порт: санация не получает права писать реплики в обход сериализации
    треда. Вставка идемпотентна, поэтому авто-откат можно повторить.
    """
    expected = backup.restore_turns()
    current = await store.list_turns(thread_id=backup.thread_id)
    present = {turn.id for turn in current if turn.id is not None}
    missing = tuple(turn for turn in expected if turn.id is not None and turn.id not in present)
    already = tuple(turn.id for turn in expected if turn.id is not None and turn.id in present)

    restored = 0
    if not dry_run and missing:
        restored = await store.insert_turns(thread_id=backup.thread_id, turns=missing)

    after = current if dry_run else await store.list_turns(thread_id=backup.thread_id)
    after_by_id = {turn.id: turn for turn in after if turn.id is not None}
    mismatches: list[RestoreMismatch] = []
    missing_after: list[UUID] = []
    for expected_turn in expected:
        if expected_turn.id is None:
            mismatches.append(
                RestoreMismatch(
                    turn_id=UUID(int=0),
                    field="id",
                    expected="<id из бэкапа>",
                    actual="null",
                )
            )
            continue
        actual = after_by_id.get(expected_turn.id)
        if actual is None:
            missing_after.append(expected_turn.id)
            continue
        for field, expected_value, actual_value in _compare(expected_turn, actual):
            if expected_value != actual_value:
                mismatches.append(
                    RestoreMismatch(
                        turn_id=expected_turn.id,
                        field=field,
                        expected=expected_value,
                        actual=actual_value,
                    )
                )

    extra = tuple(turn.id for turn in after if turn.id is not None and turn.id not in backup.turns_by_id())
    return RestoreResult(
        thread_id=backup.thread_id,
        dry_run=dry_run,
        planned_count=len(backup.turns),
        restored_count=restored,
        already_present=already,
        missing_after=tuple(missing_after),
        mismatches=tuple(mismatches),
        extra_ids=extra,
    )


def _compare(expected: DialogTurn, actual: DialogTurn) -> tuple[tuple[str, str, str], ...]:
    """Сравнить поля строки так, как они лежат в БД (payload — канонический JSON)."""
    return (
        ("seq", str(expected.seq), str(actual.seq)),
        ("role", expected.role, actual.role),
        ("content", expected.content, actual.content),
        ("payload", _canonical_payload(expected.payload), _canonical_payload(actual.payload)),
        ("task_id", str(expected.task_id), str(actual.task_id)),
    )


def _turn_json(turn: DialogTurn) -> dict[str, Any]:
    return {
        "id": str(turn.id) if turn.id is not None else None,
        "seq": turn.seq,
        "role": turn.role,
        "created_at": turn.created_at.isoformat() if turn.created_at is not None else None,
        "content": turn.content,
        # Полная строка, иначе восстановление теряет вложения (I6) и task_id.
        "payload": turn.payload,
        "task_id": turn.task_id,
    }


def _canonical_payload(payload: dict[str, Any] | None) -> str:
    if payload is None:
        return "null"
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _payload_json(
    plan: ThreadSanitationPlan,
    *,
    registry_path: Path,
    snapshot: Sequence[DialogTurn] = (),
) -> str:
    payload: dict[str, Any] = {
        "thread_id": plan.thread_id,
        "registry": str(registry_path),
        "turns": [
            {
                **_turn_json(removal.turn),
                "reason": removal.decision.reason,
                "unit": removal.decision.unit,
                "chars": removal.decision.chars,
            }
            for removal in plan.removals
        ],
        # Снимок треда до удаления: откат обязан вернуть и то, что каскад задел случайно.
        "snapshot": [_turn_json(turn) for turn in snapshot],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


__all__ = [
    "BackupTurn",
    "RestoreMismatch",
    "RestoreResult",
    "SanitationBackup",
    "read_sanitation_backup",
    "restore_thread_from_backup",
    "write_sanitation_backup",
]
