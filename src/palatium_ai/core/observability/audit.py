# src/palatium_ai/core/observability/audit.py

"""Hash-chained audit logging (append-only)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import importlib
import json
import os
import sys
import tempfile
import time

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Final

from pydantic import BaseModel, Field

from palatium_ai.core.exceptions import AuditChainIntegrityError, AuditWriteDegradedError
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text_fields

#: Платформенные примитивы лока берутся через ``importlib``, а не ``import``: модуль
#: собирается на обеих платформах, и жёсткий импорт ``fcntl``/``msvcrt`` падал бы на чужой.
#: ``Any`` здесь честнее ignore-комментариев: типы ``flock``/``locking`` не пересекаются.
_HAS_FCNTL: Final[bool] = sys.platform != "win32"
_fcntl: Any = importlib.import_module("fcntl") if _HAS_FCNTL else None
_msvcrt: Any = None if _HAS_FCNTL else importlib.import_module("msvcrt")

logger = get_logger(__name__)


@dataclass
class _ChainRecord:
    """Parsed and validated record from one audit log line."""

    line_no: int
    ts: str
    conv: str
    ev: str
    current: str
    meta: dict[str, str]
    previous: str | None = None
    stored_mac: str | None = None


GENESIS_HASH: Final[str] = "genesis"

# Размер хвостового чтения: с запасом, чтобы граница не разрывала
# UTF-8-символ в кириллических metadata (ensure_ascii=False).
_TAIL_BLOCK_SIZE: Final[int] = 8192

# Dead-letter файл для событий, не попавших в chain при OSError.
_DEAD_LETTER_SUFFIX: Final[str] = ".dead-letter.log"

_SINGLETON_LOCK = Lock()

_AUDIT_WRITE_FAILURES_TOTAL = 0  # in-process fallback; Prometheus via agent_metrics


class AuditRecord(BaseModel):
    """Запись аудит-цепочки (tamper-evident)."""

    model_config = {"frozen": True}

    timestamp: str
    conversation_id: str
    event: str
    previous_hash: str
    current_hash: str
    metadata: dict[str, str] = Field(default_factory=dict)
    integrity_mac: str | None = None


def _is_writable_dir(path: Path) -> bool:
    """True when ``path`` exists (or can be created) and accepts writes."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return os.access(path, os.W_OK)


def _fallback_audit_path() -> Path:
    """Last-resort writable location (container ``read_only: true`` + tmpfs /tmp)."""
    return Path(tempfile.gettempdir()) / "palatium-audit" / "audit-chain.log"


def _default_audit_log_path() -> Path:
    """Путь к hash-chained audit log (writable и в Docker, и локально).

    ``/app`` may exist in a hardened container whose root filesystem is mounted
    ``read_only: true`` (memory-consolidate), so existence is not writability:
    probe every candidate and fall back to the writable temp dir instead of
    raising ``OSError: Read-only file system`` on the first audit append.
    """
    candidates: list[Path] = []
    if Path("/app").is_dir():
        candidates.append(Path("/app/logs"))

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            candidates.append(parent / ".cursor" / "logs")
            break

    candidates.append(Path.cwd() / "logs")
    candidates.append(_fallback_audit_path().parent)
    for candidate in candidates:
        if _is_writable_dir(candidate):
            return candidate / "audit-chain.log"
    return _fallback_audit_path()


def _audit_hmac_secret() -> str | None:
    raw = os.getenv("AUDIT_HMAC_SECRET", "").strip()
    return raw or None


def canonical_payload(
    *,
    timestamp: str,
    conversation_id: str,
    event: str,
    metadata: dict[str, str],
) -> dict[str, object]:
    """Payload, который хэшируется. Единственная формулировка канона (040).

    Metadata опускается, когда пуста; порядок ключей — вставка, без сортировки. Функция
    модульного уровня, чтобы ротация (``audit_rotation``) и будущие читатели считали ту же
    строку, а не копировали её: расхождение здесь стоит «hash mismatch» на каждой записи.
    """
    payload: dict[str, object] = {"timestamp": timestamp, "conversation_id": conversation_id, "event": event}
    if metadata:
        payload["metadata"] = metadata
    return payload


def compute_current_hash(previous_hash: str, payload: dict[str, object]) -> str:
    """``sha256(previous_hash + canonical_json)`` — без double-hash и без ``sort_keys``."""
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    return hashlib.sha256(f"{previous_hash}{payload_json}".encode()).hexdigest()


#: Сколько ждать межпроцессный лок. Append — это чтение хвоста и одна строка: держатель
#: отпускает лок за миллисекунды, так что 5 с — это уже «кто-то завис», а не «идёт запись».
_LOCK_ACQUIRE_TIMEOUT_SEC: Final[float] = 5.0
_LOCK_POLL_SEC: Final[float] = 0.02


def chain_lock_path(chain_path: Path) -> Path:
    """Имя лока, выводимое из имени цепочки: `audit-chain.log` → `.audit-chain.lock`.

    Та же схема имени, что в ``.cursor/hooks/lib/audit_chain.py``: два писателя
    (процесс API и хук редактора) обязаны исключать друг друга, иначе цепочка ветвится и
    дневной верификатор показывает «chain break» — то есть подделку, которой не было.
    """
    return chain_path.parent / f".{chain_path.stem}.lock"


def chain_lock(chain_path: Path, *, timeout: float = _LOCK_ACQUIRE_TIMEOUT_SEC) -> contextlib.AbstractContextManager[None]:
    """Межпроцессный лок цепочки для операций, которые её **заменяют** (ротация).

    Append берёт лок внутри себя; ротация обязана взять тот же лок снаружи, иначе хук может
    дописать запись в файл между чтением и ``replace`` — и эта запись исчезнет, хотя
    ``append`` вернул успех.
    """
    return _cross_process_lock(chain_lock_path(chain_path), timeout=timeout)


@contextlib.contextmanager
def _cross_process_lock(lock_path: Path, *, timeout: float = _LOCK_ACQUIRE_TIMEOUT_SEC) -> Iterator[None]:
    """Эксклюзивный лок файла цепочки, общий с Python-хуками (040).

    Два механизма, один протокол на платформу:

    * POSIX — ``flock``: ядро снимает блокировку при смерти держателя, поэтому «устаревший
      лок» здесь невозможен по построению;
    * Windows — ``msvcrt.locking`` на первых двух байтах: блокировка принадлежит handle и
      снимается закрытием handle (проверено: убитый держатель лок не оставляет).

    ``O_EXCL``-файл, который использовали раньше, этого свойства не имеет: убитый процесс
    оставлял вечный лок, и каждая следующая запись ждала таймаут. По этой же причине здесь
    нет эвристики «снять лок старше N секунд» — она могла бы снять **живую** блокировку и
    как раз разветвить цепочку.

    Таймаут — не OSError: запись просто не состоялась, и вызывающий обязан деградировать, а
    не уронить ход (020: аудит не блокирует пользовательский сценарий).
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.touch(exist_ok=True)
    with lock_path.open("r+b") as handle:
        if _HAS_FCNTL:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise AuditWriteDegradedError(
                            f"audit chain lock {lock_path} busy > {timeout}s; event not written"
                        ) from None
                    time.sleep(_LOCK_POLL_SEC)
            try:
                yield
            finally:
                _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
            return

        # Windows: LK_NBLCK на первых двух байтах от начала файла. Содержимое лока не нужно:
        # читать диапазон, который держит другой процесс, нельзя (PermissionError), а
        # блокировать байты за EOF можно — поэтому файл остаётся пустым.
        handle.seek(0)
        deadline = time.monotonic() + timeout
        while True:
            try:
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 2)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise AuditWriteDegradedError(f"audit chain lock {lock_path} busy > {timeout}s; event not written") from None
                time.sleep(_LOCK_POLL_SEC)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 2)


def _normalize_timestamp(raw: str) -> str:
    """Нормализует timestamp к единому формату ``YYYY-MM-DDTHH:MM:SSZ``.

    Продов bug: смесь ``+00:00`` и ``Z`` ломает парсинг downstream.
    Единая точка нормализации убирает класс ошибок целиком.
    """
    try:
        # py3.11+: fromisoformat понимает суффикс Z (FURB162).
        dt = datetime.fromisoformat(raw)
    except ValueError:
        logger.warning("audit timestamp is not ISO-8601: %r", raw[:64])
        return raw
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    # astimezone(UTC): конвертирует смещение, а не переклеивает tzinfo (иначе +03:00 → неверный момент).
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(slots=True)
class AuditChainLogger:
    """Append-only audit writer with sha256 hash chaining.

    Invariants
    ----------
    - Single-writer: ровно один процесс на file_path. threading.Lock
      защищает только потоки внутри процесса; межпроцессная конкуренция
      порождает развилки цепочки и молча теряет tamper-evidence.
      При масштабировании >1 worker — вынести chain в БД с row-lock.
    - Отказ записи (OSError) НЕ прерывает бизнес-флоу: событие уходит в
      dead-letter файл, инкрементируется счётчик, вызывающему возвращается
      AuditWriteDegradedError. Повреждение существующей цепочки — fail loud
      (AuditChainIntegrityError): это сигнал о tamper или corruption.
    """

    file_path: Path
    hmac_secret: str | None = None
    _lock: Lock = field(default_factory=Lock, repr=False)
    #: Set once the chain moved off an unwritable ``AUDIT_LOG_FILE`` (read-only rootfs).
    _redirected: bool = field(default=False, repr=False, compare=False)

    def _read_last_current_hash(self) -> str:
        """Читает current_hash последней валидной записи хвоста файла.

        Хвост читается блоком и декодируется с обрезкой по границе строк:
        UTF-8-символ в середине блока больше не роняет чтение, а
        недописанная последняя строка (crash mid-write) отбрасывается.
        """
        if not self.file_path.exists():
            return GENESIS_HASH

        try:
            with self.file_path.open("rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size == 0:
                    return GENESIS_HASH
                start = max(size - _TAIL_BLOCK_SIZE, 0)
                f.seek(start)
                raw_tail = f.read()
        except OSError as exc:
            raise AuditChainIntegrityError(f"Unable to read audit chain at {self.file_path}: {exc}") from exc

        text = raw_tail.decode("utf-8", errors="ignore")
        lines = [line for line in text.splitlines() if line.strip()]
        if start > 0 and not text.endswith("\n") and lines:
            lines = lines[:-1]
        if not lines:
            return GENESIS_HASH

        last = lines[-1]
        try:
            record = json.loads(last)
        except json.JSONDecodeError as exc:
            raise AuditChainIntegrityError(f"Corrupt audit chain JSON at {self.file_path}") from exc
        if not isinstance(record, dict):
            raise AuditChainIntegrityError(f"Corrupt audit chain record shape at {self.file_path}")
        current = record.get("current_hash")
        if not isinstance(current, str) or not current.strip():
            raise AuditChainIntegrityError(f"Missing current_hash in last audit record at {self.file_path}")
        return current

    @staticmethod
    def _canonical_payload(
        *,
        timestamp: str,
        conversation_id: str,
        event: str,
        metadata: dict[str, str],
    ) -> dict[str, object]:
        """Канонический payload — делегирует модульной функции (одна формула на всех)."""
        return canonical_payload(
            timestamp=timestamp,
            conversation_id=conversation_id,
            event=event,
            metadata=metadata,
        )

    def _compute_current_hash(self, previous_hash: str, payload: dict[str, object]) -> str:
        return compute_current_hash(previous_hash, payload)

    def _compute_integrity_mac(self, current_hash: str) -> str | None:
        if not self.hmac_secret:
            return None
        return hmac.new(
            self.hmac_secret.encode("utf-8"),
            current_hash.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def append(
        self,
        *,
        timestamp: str,
        conversation_id: str,
        event: str,
        metadata: dict[str, str] | None = None,
    ) -> AuditRecord:
        """Записывает запись в файл синхронно."""
        meta = dict(metadata or {})
        try:
            scan_text_fields(meta, prefix="audit.metadata")
        except SecretScanError as exc:
            logger.warning(
                "audit.append.blocked_secret",
                audit_event=event,
                conversation_id=conversation_id,
            )
            raise AuditChainIntegrityError(str(exc)) from exc
        normalized_ts = _normalize_timestamp(timestamp)

        # Лок берётся до чтения хвоста: read-modify-write без него — это две записи с
        # одинаковым previous_hash, если второй писатель (хук редактора) вклинился
        # между чтением и записью. Файловый лок поверх threading.Lock, потому что
        # threading.Lock не виден другому процессу.
        # При аварийном redirect на temp (read_only mount) лок остаётся на прежнем пути;
        # следующий append возьмёт лок уже нового файла — fallback-путь всё равно
        # уникален для процесса.
        with self._lock, _cross_process_lock(chain_lock_path(self.file_path)):
            previous_hash = self._read_last_current_hash()
            payload = self._canonical_payload(
                timestamp=normalized_ts,
                conversation_id=conversation_id,
                event=event,
                metadata=meta,
            )
            current_hash = self._compute_current_hash(previous_hash, payload)
            integrity_mac = self._compute_integrity_mac(current_hash)
            record = AuditRecord(
                timestamp=normalized_ts,
                conversation_id=conversation_id,
                event=event,
                previous_hash=previous_hash,
                current_hash=current_hash,
                metadata=meta,
                integrity_mac=integrity_mac,
            )

            self._append_record(record)
            return record

    def _append_record(self, record: AuditRecord) -> None:
        """Append one serialized record; a read-only mount falls back to temp dir."""
        try:
            self._write_line(record)
        except OSError:
            if not self._redirect_to_writable_path():
                raise
            self._write_line(record)

    def _write_line(self, record: AuditRecord) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        with self.file_path.open("a", encoding="utf-8") as f:
            f.write(record.model_dump_json(ensure_ascii=False, exclude_none=True))
            f.write("\n")
            f.flush()
            # os.fsync(f.fileno()) — раскомментировать, если аудит
            # является комплаенс-требованием (цена: latency per record)

    def _redirect_to_writable_path(self) -> bool:
        """Move the chain to a writable temp file after an ``OSError`` (once).

        Happens when ``AUDIT_LOG_FILE`` is pinned to a path on a ``read_only``
        container filesystem: the process must keep auditing instead of failing
        every turn. The move is loud (CRITICAL) because the chain forks here.
        """
        if self._redirected:
            return False
        fallback = _fallback_audit_path()
        if not _is_writable_dir(fallback.parent):
            return False
        logger.critical(
            "audit log path is not writable; redirecting chain to temp dir",
            previous_path=str(self.file_path),
            fallback_path=str(fallback),
        )
        self.file_path = fallback
        self._redirected = True
        return True

    async def append_async(
        self,
        *,
        timestamp: str,
        conversation_id: str,
        event: str,
        metadata: dict[str, str] | None = None,
    ) -> AuditRecord:
        """Асинхронная обёртка над append().

        Контракт ошибок:
        - AuditChainIntegrityError → пробрасывается (fail loud):
          повреждение существующей цепочки — сигнал tamper/corruption.
        - AuditWriteDegradedError → пробрасывается, но бизнес-флоу обязан его
          проглотить и продолжить: отказ диска не должен ронять
          пользовательский сценарий (см. ResearcherAgent).
        """
        try:
            return await asyncio.to_thread(
                self.append,
                timestamp=timestamp,
                conversation_id=conversation_id,
                event=event,
                metadata=metadata,
            )
        except AuditChainIntegrityError:
            raise
        except (OSError, AuditWriteDegradedError) as exc:
            global _AUDIT_WRITE_FAILURES_TOTAL
            _AUDIT_WRITE_FAILURES_TOTAL += 1
            agent_metrics.record_audit_write_failure()
            logger.exception(
                "audit append failed (chain degraded)",
                audit_event=event,
                conversation_id=conversation_id,
            )
            await asyncio.to_thread(
                self._write_dead_letter,
                timestamp=timestamp,
                conversation_id=conversation_id,
                event=event,
                metadata=metadata,
            )
            if isinstance(exc, AuditWriteDegradedError):
                # Лок не был взят за таймаут: событие сохранено в dead-letter, ход продолжается.
                raise
            raise AuditWriteDegradedError(
                f"Audit chain write failed for event={event!r}; event preserved in dead-letter"
            ) from None

    def _write_dead_letter(
        self,
        *,
        timestamp: str,
        conversation_id: str,
        event: str,
        metadata: dict[str, str] | None,
    ) -> None:
        """Сохраняет событие вне цепочки — best effort, без raise."""
        try:
            dead_letter_path = self.file_path.with_suffix(_DEAD_LETTER_SUFFIX)
            dead_letter_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "timestamp": timestamp,
                "conversation_id": conversation_id,
                "event": event,
                "metadata": metadata or {},
                "reason": "chain_write_failed",
            }
            with dead_letter_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False))
                f.write("\n")
        except OSError:
            # dead-letter тоже недоступен — остаётся только лог
            logger.critical(
                "audit dead-letter write ALSO failed; event lost from disk: event=%s conv=%s meta=%s",
                event,
                conversation_id,
                metadata,
            )

    def last_hash(self) -> str:
        """``current_hash`` последней записи (публичная обёртка для ротации и верификатора).

        ``GENESIS_HASH`` для пустого/отсутствующего файла. Ошибка чтения — исключение, а не
        genesis: «не смог прочитать» и «цепочка начинается с нуля» — разные факты, и второй
        молча стёр бы историю из проверки.
        """
        return self._read_last_current_hash()

    def verify_chain(self, *, limit: int | None = None, anchor: str = GENESIS_HASH) -> list[str]:
        """Проверяет целостность цепочки; возвращает список ошибок.

        Пустой список = цепочка валидна от ``anchor``. ``anchor`` — это ``current_hash``
        последней записи холодного файла после ротации: без него первый же блок горячего
        файла читался бы как «chain break», то есть как подделка, которой не было (040).

        ``limit`` считает записи от начала файла — это отладочный режим, а не tail-проверка:
        повреждение хвоста при нём остаётся невидимым.
        """
        errors: list[str] = []
        if not self.file_path.exists():
            return errors

        previous = anchor
        with self.file_path.open("r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                if limit is not None and line_no > limit:
                    break
                rec = self._parse_record(line_no, line, errors)
                if rec is None:
                    continue
                errors.extend(self._check_chain_link(rec, previous))
                previous = rec.current
        return errors

    def _parse_record(self, line_no: int, line: str, errors: list[str]) -> _ChainRecord | None:
        """Parse and validate one audit log line, appending errors to the list."""
        line = line.strip()
        if not line:
            return None
        try:
            rec: object = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"line {line_no}: not valid JSON")
            return None
        if not isinstance(rec, dict):
            errors.append(f"line {line_no}: record is not an object")
            return None

        ts = rec.get("timestamp")
        conv = rec.get("conversation_id")
        ev = rec.get("event")
        current = rec.get("current_hash")
        meta = rec.get("metadata", {})
        if not isinstance(ts, str) or not isinstance(conv, str) or not isinstance(ev, str) or not isinstance(current, str):
            errors.append(f"line {line_no}: missing required fields")
            return None
        if not isinstance(meta, dict):
            errors.append(f"line {line_no}: metadata is not an object")
            return None

        return _ChainRecord(
            line_no=line_no,
            ts=ts,
            conv=conv,
            ev=ev,
            current=current,
            meta={str(k): str(v) for k, v in meta.items()},
            previous=rec.get("previous_hash"),
            stored_mac=rec.get("integrity_mac"),
        )

    def _check_chain_link(self, rec: _ChainRecord, previous_hash: str) -> list[str]:
        """Verify hash chain continuity and integrity MAC for one record."""
        part_errors: list[str] = []
        ln = rec.line_no

        if rec.previous != previous_hash:
            part_errors.append(f"line {ln}: chain break")

        payload = self._canonical_payload(
            timestamp=rec.ts,
            conversation_id=rec.conv,
            event=rec.ev,
            metadata=rec.meta,
        )
        expected = self._compute_current_hash(previous_hash, payload)
        if rec.current != expected:
            part_errors.append(f"line {ln}: hash mismatch")

        if self.hmac_secret and isinstance(rec.stored_mac, str):
            computed_mac = self._compute_integrity_mac(rec.current) or ""
            if not hmac.compare_digest(rec.stored_mac, computed_mac):
                part_errors.append(f"line {ln}: MAC mismatch")

        return part_errors


_LOGGER: AuditChainLogger | None = None


def get_audit_logger() -> AuditChainLogger:
    """Singleton writer (потокобезопасное создание).

    Два конкурентных инстанса = две развилки цепочки, поэтому создание
    защищено lock'ом, а не только check-then-act.
    """
    global _LOGGER
    if _LOGGER is not None:
        return _LOGGER

    with _SINGLETON_LOCK:
        # Re-check inside the lock: mypy narrows the global to None after the guard
        # above, but another thread may have created the logger while this one was
        # waiting, and two instances would fork the hash chain (020).
        if _LOGGER is None:
            env_path = os.getenv("AUDIT_LOG_FILE")
            file_path = Path(env_path) if env_path else _default_audit_log_path()
            _LOGGER = AuditChainLogger(file_path=file_path, hmac_secret=_audit_hmac_secret())
        return _LOGGER


def reset_audit_logger_for_tests() -> None:
    """Clear singleton (unit tests only)."""
    global _LOGGER
    with _SINGLETON_LOCK:
        _LOGGER = None
