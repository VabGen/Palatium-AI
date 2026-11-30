# src/palatium_ai/application/services/attachment_read_memo.py

"""Memo одного хода для тела вложения (SPEC-002 §5, 070).

Дефект из лога: ``attachment_read.ocr_cached chars=16873`` трижды в одном ходу — одно и то
же тело читалось из derived-блоба и разбиралось из JSON на каждом шаге воркера. Тело не
может измениться внутри хода: ``seal`` (``content_sha256``) проставляется на
complete/reingest, а повторная загрузка — это другая строка.

Область — **один ход**, а не кэш процесса. Глобальный кэш отдал бы текст повторно
загруженного вложения следующему ходу, то есть ровно ту устаревшую «доказательную базу»,
которую запрещают fence-контракты. Поэтому memo живёт рядом с
``turn_attachment_context`` и умирает вместе с ним — это один и тот же owner границы хода.

Ключ без seal не создаётся: если идентичность содержимого не подтверждена (старая строка
без ``content_sha256``), переиспользовать прочитанное нельзя — fail-closed, повторное
чтение дешевле неверного ответа.

Граница, которую memo **не** закрывает: одновременные запросы внутри одного хода. Проверка
memo и чтение блоба разделены ``await``, поэтому два параллельных шага могут прочитать тело
дважды. Шаги воркера в графе последовательны, и дефект из лога — именно последовательные
повторы; single-flight здесь не вводится, чтобы не держать future в ``ContextVar`` и не
менять семантику ошибок чтения.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from palatium_ai.domain.attachments.content import AttachmentContent

#: Префикс ключа из SPEC-002 §5: ``att:read:{attachment_id}:{seal}``.
READ_MEMO_KEY_PREFIX = "att:read"


class TurnReadMemo:
    """Bodies read during one turn, keyed by attachment id + seal.

    ``None`` is a meaningful entry: "this row was parsed and yielded no text" — memoised so
    a missing blob or an OCR-less scan is not retried on every step of the same turn.
    """

    def __init__(self) -> None:
        self._entries: dict[str, AttachmentContent | None] = {}

    def __contains__(self, key: object) -> bool:
        """True when this turn already read (or tried to read) that key."""
        return isinstance(key, str) and key in self._entries

    def __len__(self) -> int:
        """Number of distinct bodies touched during the turn."""
        return len(self._entries)

    def peek(self, key: str) -> AttachmentContent | None:
        """Return the memoised body (or ``None`` for a remembered empty parse)."""
        return self._entries.get(key)

    def store(self, key: str, content: AttachmentContent | None) -> None:
        """Remember one body for the rest of the turn (later writes win: last read is freshest)."""
        self._entries[key] = content


_current: ContextVar[TurnReadMemo | None] = ContextVar("attachment_read_memo", default=None)


def get_attachment_read_memo() -> TurnReadMemo | None:
    """Return the memo bound to the active turn, or ``None`` outside a turn."""
    return _current.get()


@contextmanager
def turn_attachment_read_memo(memo: TurnReadMemo | None = None) -> Iterator[TurnReadMemo]:
    """Bind a memo for one turn; the previous binding (if any) is restored on exit."""
    active = memo if memo is not None else TurnReadMemo()
    token: Token[TurnReadMemo | None] = _current.set(active)
    try:
        yield active
    finally:
        _current.reset(token)


def read_memo_key(attachment_id: object, seal: str | None) -> str | None:
    """``att:read:{id}:{seal}``; ``None`` when the row carries no content seal."""
    if seal is None:
        return None
    scoped = str(seal).strip()
    if not scoped:
        return None
    return f"{READ_MEMO_KEY_PREFIX}:{attachment_id}:{scoped}"


__all__ = [
    "READ_MEMO_KEY_PREFIX",
    "TurnReadMemo",
    "get_attachment_read_memo",
    "read_memo_key",
    "turn_attachment_read_memo",
]
