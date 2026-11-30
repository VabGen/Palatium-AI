#!/usr/bin/env python
"""lib/audit_chain.py — hash-chained запись в audit-chain.log (040, 020).

Канон формата — `src/palatium_ai/core/observability/audit.py` (продукт, его же читает
`scripts/verify_audit_chain.py`):

    payload      = {timestamp, conversation_id, event, metadata?}
    current_hash = sha256(previous_hash + json(payload, ensure_ascii=False,
                                               separators=(",", ":"), sort_keys=False))

Хук **не импортирует** продукт: он запускается `uv run --no-project` с таймаутом 15 с и
обязан работать, даже если окружение проекта сломано. Поэтому формула продублирована — но
не «примерно»: совпадение доказывают `scripts/check_hooks_health.py` (parity-строка),
`tests/unit/test_audit_chain_hook_parity.py` (тот же вектор + продуктовый верификатор на
цепочке, записанной хуком).

История дефекта. Прежняя редакция считала `sha256(previous + sha256(canonical_sorted_json))`
и клала `conversation_id` в произвольные extra-поля. Оба писателя (хук и продукт) писали в
**один** файл, поэтому `scripts/verify_audit_chain.py` на живой цепочке выдавал 59 ошибок
«chain break / hash mismatch»: контроль 040 был красным, а причина выглядела как подделка.
Плюс `append` читал файл целиком (21 МБ на каждую shell-команду).

Контракт отказа: `append_event` НИКОГДА не бросает наружу — падение аудита не должно
блокировать команду агента (020: shell/read fail open). Повреждение хвоста при этом не
«сбрасывается в genesis»: цепочка помечается `CHAIN-CORRUPTED-…`, чтобы подмена осталась
видна навсегда.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time

from datetime import UTC, datetime
from pathlib import Path
from typing import Final

try:
    import fcntl  # POSIX only — недоступен на Windows

    _HAS_FCNTL = True
except ImportError:  # pragma: no cover — Windows
    _HAS_FCNTL = False

try:
    import msvcrt  # Windows only — блокировка байтового диапазона
except ImportError:  # pragma: no cover — POSIX
    msvcrt = None  # type: ignore[assignment]

_HOOKS_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_LOG_DIR: Final[Path] = _HOOKS_ROOT.parent / "logs"

#: Genesis цепочки — то же значение, что `GENESIS_HASH` в продуктовом логгере.
GENESIS_HASH: Final[str] = "genesis"

#: ``conversation_id`` для событий, у которых нет диалога (shell-хук, git-gate).
#: Продуктовая модель требует поле строкой; выдумывать UUID значило бы врать в аудите.
HOOK_ACTOR: Final[str] = "hook"

#: Хвост читается блоками, а не файлом целиком: цепочка растёт монотонно (на 2026-11-19 —
#: 21 МБ), и `read_text()` на каждый shell-команде был основным источником задержки.
_TAIL_BLOCK_SIZE: Final[int] = 8192
#: Потолок роста блока: запись длиннее мегабайта — это уже не наш формат, честнее пометить
#: цепочку повреждённой, чем читать файл целиком.
_TAIL_MAX_BYTES: Final[int] = 1 << 20

_LOCK_TIMEOUT_SEC: Final[float] = 5.0
_LOCK_POLL_SEC: Final[float] = 0.05

#: Продуктовый логгер читает тот же `AUDIT_LOG_FILE`; один ключ — одна цепочка (055).
_LOG_PATH_ENV: Final[str] = "AUDIT_LOG_FILE"


def log_file() -> Path:
    """Путь цепочки: ``AUDIT_LOG_FILE`` (как в продукте) или ``.cursor/logs/audit-chain.log``."""
    configured = os.getenv(_LOG_PATH_ENV, "").strip()
    return Path(configured) if configured else _DEFAULT_LOG_DIR / "audit-chain.log"


def canonical_payload(
    *,
    timestamp: str,
    conversation_id: str,
    event: str,
    metadata: dict[str, str],
) -> dict[str, object]:
    """Payload, который хэшируется — байт-в-байт как ``AuditChainLogger._canonical_payload``.

    Metadata опускается, когда пуста: продуктовый верификатор строит payload из того же
    правила, и любое расхождение здесь стоит «hash mismatch» на каждой записи.
    """
    payload: dict[str, object] = {"timestamp": timestamp, "conversation_id": conversation_id, "event": event}
    if metadata:
        payload["metadata"] = metadata
    return payload


def chain_hash(previous_hash: str, payload: dict[str, object]) -> str:
    """``sha256(previous_hash + canonical_json)`` — формула продукта, не своя.

    ``sort_keys=False`` намеренно: порядок ключей задаёт вставка (timestamp, conversation_id,
    event, metadata), и верификатор вычисляет ту же строку. Сортировка здесь — это как раз
    тот дефект, из-за которого цепочка была красной.
    """
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    return hashlib.sha256(f"{previous_hash}{encoded}".encode()).hexdigest()


def conversation_id_from(payload: dict[str, object] | None) -> str:
    """Conversation id из hook-пейлоада либо ``HOOK_ACTOR`` для событий без диалога."""
    raw = str((payload or {}).get("conversation_id") or "").strip()
    return raw or HOOK_ACTOR


def _corrupt_marker(line: bytes) -> str:
    """Пометить цепочку повреждённой — не сбросить в genesis (иначе подмена станет невидимой)."""
    digest = hashlib.sha256(line).hexdigest()
    print(
        f"🚨 audit-chain: последняя запись в {log_file()} не парсится — цепочка помечена как CORRUPTED, не сброшена в genesis",
        file=sys.stderr,
    )
    return f"CHAIN-CORRUPTED-{digest}"


def _last_record_line(path: Path) -> bytes | None:
    """Последняя **завершённая** строка файла, прочитанная только с хвоста.

    Возвращает ``None`` для пустого файла и для недописанной последней строки (краш посреди
    записи): незавершённая запись не является звеном цепочки, но и не повод начинать заново.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size == 0:
        return None

    block = _TAIL_BLOCK_SIZE
    while True:
        start = max(size - block, 0)
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                raw = handle.read()
        except OSError:
            return None

        # Байтовая граница, не текстовая: резать UTF-8 посреди символа нельзя.
        complete = raw
        if not raw.endswith(b"\n"):
            cut = raw.rfind(b"\n")
            complete = raw[: cut + 1] if cut >= 0 else b""
        lines = [line for line in complete.split(b"\n") if line.strip()]
        if start > 0 and lines:
            # Первая строка блока могла начаться до его начала — это обрывок.
            lines = lines[1:]
        if lines:
            return lines[-1]
        if start == 0 or block >= _TAIL_MAX_BYTES:
            return None
        block = min(block * 4, _TAIL_MAX_BYTES)


def _previous_hash(path: Path) -> str:
    """``current_hash`` последней записи, ``genesis`` для нового файла, маркер для порчи."""
    line = _last_record_line(path)
    if line is None:
        return GENESIS_HASH
    try:
        record: object = json.loads(line)
    except ValueError:  # JSONDecodeError и UnicodeDecodeError — оба ValueError
        return _corrupt_marker(line)
    if not isinstance(record, dict):
        return _corrupt_marker(line)
    current = record.get("current_hash")
    if not isinstance(current, str) or not current.strip():
        return _corrupt_marker(line)
    return current


class _FileLock:
    """Эксклюзивный лок цепочки — тот же протокол, что у продукта (040, `audit.py`).

    POSIX — ``flock``, Windows — ``msvcrt.locking`` на двух байтах. Обе блокировки
    принадлежат handle и снимаются ОС при смерти держателя, поэтому «устаревшего лока» не
    существует: прежняя O_EXCL-схема оставляла вечный лок после каждого убитого хука, а
    эвристика «снять лок старше 2 с» могла снять **живую** блокировку и разветвить цепочку.

    Имя лока выводится из имени цепочки одинаково на обеих платформах
    (``audit-chain.log`` → ``.audit-chain.lock``), чтобы продуктовый логгер и хук спорили
    за один и тот же файл, а не за два разных.
    """

    def __init__(self, lock_path: Path, timeout: float = _LOCK_TIMEOUT_SEC) -> None:
        self._lock_path = lock_path
        self._timeout = timeout
        self._fh: object | None = None

    def __enter__(self) -> _FileLock:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path.touch(exist_ok=True)
        handle = open(self._lock_path, "r+b")
        self._fh = handle
        deadline = time.monotonic() + self._timeout
        if _HAS_FCNTL:
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]
                    return self
                except BlockingIOError as err:
                    if time.monotonic() >= deadline:
                        handle.close()
                        self._fh = None
                        raise TimeoutError(f"audit-chain: flock {self._lock_path} занят > {self._timeout}s") from err
                    time.sleep(_LOCK_POLL_SEC)

        # Windows: диапазон фиксирован (2 байта от начала). Содержимое не нужно: читать
        # залоченный диапазон нельзя, а блокировать байты за EOF можно — файл пуст.
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 2)  # type: ignore[union-attr]
                return self
            except OSError as err:
                if time.monotonic() >= deadline:
                    handle.close()
                    self._fh = None
                    raise TimeoutError(f"audit-chain: lock {self._lock_path} занят > {self._timeout}s") from err
                time.sleep(_LOCK_POLL_SEC)

    def __exit__(self, *exc: object) -> None:
        handle = self._fh
        if handle is None:
            return
        self._fh = None
        if _HAS_FCNTL:
            with contextlib.suppress(OSError):
                fcntl.flock(handle, fcntl.LOCK_UN)  # type: ignore[attr-defined]
        else:
            with contextlib.suppress(OSError):
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 2)  # type: ignore[union-attr]
        handle.close()  # type: ignore[attr-defined]
        # Файл НЕ удаляем: удаление лок-файла между unlock и следующим open() создаёт
        # гонку, в которой два писателя считают, что лок свободен.


def _ends_with_newline(path: Path) -> bool:
    """True for an empty/absent file and for a file whose last byte closes a record.

    A crash mid-write leaves a partial line. Appending straight to it concatenates two
    records into one unparseable line, so the next record would be lost as well as the
    broken one; a single newline keeps the damage to the record that was already damaged.
    """
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                return True
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) == b"\n"
    except OSError:
        return True


def append_event(
    event: str,
    metadata: dict[str, object] | None = None,
    *,
    conversation_id: str = HOOK_ACTOR,
) -> dict[str, object] | None:
    """Дописать событие в цепочку; вернуть запись или ``None`` при отказе.

    ``metadata`` приводится к строкам до хэширования: продуктовая модель объявляет
    ``dict[str, str]``, и верификатор сравнивает ровно те значения, что лежат в файле.
    ``None``-значения опускаются — это «поля нет», а не строка ``"None"``.
    """
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = {str(key): str(value) for key, value in (metadata or {}).items() if value is not None}
    path = log_file()

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Имя лока выводится из имени цепочки одинаково на обеих платформах — ровно та же
        # формула в продуктовом `audit.py::chain_lock_path`, поэтому два писателя стоят в
        # одной очереди, а не в двух.
        with _FileLock(path.parent / f".{path.stem}.lock"):
            previous_hash = _previous_hash(path)
            payload = canonical_payload(
                timestamp=timestamp,
                conversation_id=conversation_id,
                event=event,
                metadata=meta,
            )
            record: dict[str, object] = {
                "timestamp": timestamp,
                "conversation_id": conversation_id,
                "event": event,
                "previous_hash": previous_hash,
                "current_hash": chain_hash(previous_hash, payload),
            }
            if meta:
                record["metadata"] = meta
            separator = "" if _ends_with_newline(path) else "\n"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(separator + json.dumps(record, ensure_ascii=False) + "\n")
        return record
    except Exception as exc:  # noqa: BLE001  # аудит не блокирует команду агента (020)
        print(f"⚠️  audit-chain: событие {event} НЕ записано ({type(exc).__name__}: {exc})", file=sys.stderr)
        return None


__all__ = [
    "GENESIS_HASH",
    "HOOK_ACTOR",
    "append_event",
    "canonical_payload",
    "chain_hash",
    "conversation_id_from",
    "log_file",
]
