# src/palatium_ai/application/services/turn_file_reference_memo.py

"""Memo одного хода для ``AttachmentReferenceResolver.resolve`` (sprint C).

Дефект из лога: ``attachment_reference.resolve`` дважды за turn с одним и тем же
``several_thread_files`` / ``score_top=0`` — pre-graph probe и researcher (или mid-graph
re-probe) повторяли registry+policy без новой информации. Исход резолва внутри хода
детерминирован для одного ``(hint, filename, all_requested)``: вложения не меняются
между шагами графа.

Область — **один ход**, рядом с ``turn_attachment_context`` / ``turn_attachment_read_memo``.
Глобальный кэш отдал бы устаревший выбор файла следующему ask. ``resolve_explicit``
и ``resolve_choice_answer`` не мемоизируются здесь: они другие контракты (card pick /
worded answer).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from palatium_ai.domain.policies.file_reference import FileReferenceResolution


class TurnFileReferenceMemo:
    """Resolutions remembered for one turn, keyed by ask identity."""

    def __init__(self) -> None:
        self._entries: dict[str, FileReferenceResolution] = {}

    def __len__(self) -> int:
        """Number of distinct ask identities resolved during the turn."""
        return len(self._entries)

    @staticmethod
    def key(
        *,
        hint_text: str = "",
        filename: str = "",
        all_requested: bool = False,
        active_document_id: str = "",
    ) -> str:
        """Stable key: plurality + name + hint + active-document tie-break."""
        return (
            f"{int(all_requested)}\0"
            f"{(filename or '').strip().casefold()}\0"
            f"{(hint_text or '').strip()}\0"
            f"{(active_document_id or '').strip()}"
        )

    def peek(self, key: str) -> FileReferenceResolution | None:
        return self._entries.get(key)

    def store(self, key: str, resolution: FileReferenceResolution) -> None:
        self._entries[key] = resolution


_current: ContextVar[TurnFileReferenceMemo | None] = ContextVar(
    "file_reference_memo",
    default=None,
)


def get_file_reference_memo() -> TurnFileReferenceMemo | None:
    """Return the memo bound to the active turn, or ``None`` outside a turn."""
    return _current.get()


@contextmanager
def turn_file_reference_memo(
    memo: TurnFileReferenceMemo | None = None,
) -> Iterator[TurnFileReferenceMemo]:
    """Bind a resolve memo for one turn; restore the previous binding on exit."""
    active = memo if memo is not None else TurnFileReferenceMemo()
    token: Token[TurnFileReferenceMemo | None] = _current.set(active)
    try:
        yield active
    finally:
        _current.reset(token)


__all__ = [
    "TurnFileReferenceMemo",
    "get_file_reference_memo",
    "turn_file_reference_memo",
]
