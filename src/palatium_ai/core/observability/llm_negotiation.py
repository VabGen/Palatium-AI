# src/palatium_ai/core/observability/llm_negotiation.py

"""Один отчёт о согласовании осей на ход, а не на каждый вызов (SPEC-006 §6).

Дефект, который закрывается: сессия на 107 одинаковых записей `llm.reasoning_effort.dropped`
скрывала настоящие проблемы — ровно то, из-за чего лог перестают читать. Решение из спеки:
одинаковый набор дропов для одной модели отчитывается **один раз**, в формате Gherkin —
`llm.params.negotiated` с `dropped=[...]` и `reason`.

Граница «один раз» — ход: `turn_llm_negotiation()` связывается в раннере рядом с
`turn_token_usage()`. Если контекст хода не связан (скрипт, тест, прямой вызов адаптера),
отчёт всё равно не повторяется в рамках процесса: без этого `python -m` утилиты давали бы
тот же шум. Сбрасывать глобальный набор вручную не нужно — он живёт только как страховка
для путей без хода.
"""

from __future__ import annotations

import threading

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field

from palatium_ai.core.logging import get_logger

logger = get_logger(__name__)

#: Ключ дедупликации: одна модель + один и тот же набор дропов.
_NegotiationKey = tuple[str, tuple[str, ...]]


@dataclass
class TurnNegotiationCollector:
    """Уже отчитанные наборы дропов в рамках одного хода."""

    reported: set[_NegotiationKey] = field(default_factory=set)

    def claim(self, *, model: str, dropped: tuple[str, ...]) -> bool:
        """True for the first report of this ``(model, dropped)`` in the turn."""
        key: _NegotiationKey = (model, dropped)
        if key in self.reported:
            return False
        self.reported.add(key)
        return True


_current: ContextVar[TurnNegotiationCollector | None] = ContextVar("turn_llm_negotiation", default=None)
#: Fallback for calls outside a turn (scripts/tests): report once per process, not per call.
_process_reported: set[_NegotiationKey] = set()
_process_lock = threading.Lock()


def get_turn_negotiation_collector() -> TurnNegotiationCollector | None:
    """Return the collector for the active turn, if any."""
    return _current.get()


@contextmanager
def turn_llm_negotiation() -> Iterator[TurnNegotiationCollector]:
    """Bind a fresh negotiation collector for one turn."""
    collector = TurnNegotiationCollector()
    token: Token[TurnNegotiationCollector | None] = _current.set(collector)
    try:
        yield collector
    finally:
        _current.reset(token)


def reset_process_negotiation_dedupe() -> None:
    """Test helper: forget the process-wide fallback set."""
    with _process_lock:
        _process_reported.clear()


def report_negotiation(
    *,
    provider: str,
    model: str,
    requested: Mapping[str, object],
    applied: Mapping[str, object],
    dropped: tuple[str, ...],
    reason: str,
) -> bool:
    """Emit ``llm.params.negotiated`` once per ``(model, dropped)``; return whether it logged.

    Both sides travel in the event (C5): ``requested_params`` and ``applied_params`` next to
    ``dropped``. The harness line is written before the request exists and can only say what
    was *requested*; only this report knows what the provider actually receives, so a reader
    never has to infer one from the other.

    ``dropped`` stays the caller's value — ``negotiate`` is the one owner of the decision —
    and is checked against the payloads: a name in ``dropped`` must be requested and absent
    from ``applied``. A post-hoc drop (a name nothing asked for, or an axis still sent) is a
    contradiction, not a log entry, so it raises instead of being rendered.

    Ничего не пишет, если дропов нет: «всё применилось» — это норма, а не событие.
    """
    if not dropped:
        return False
    _assert_dropped_matches(requested=requested, applied=applied, dropped=dropped)
    collector = _current.get()
    if collector is not None:
        first = collector.claim(model=model, dropped=dropped)
    else:
        key: _NegotiationKey = (model, dropped)
        with _process_lock:
            first = key not in _process_reported
            if first:
                _process_reported.add(key)
    if not first:
        return False
    logger.info(
        "llm.params.negotiated",
        provider=provider,
        model=model,
        requested_params=dict(requested),
        applied_params=dict(applied),
        dropped=list(dropped),
        reason=reason,
    )
    return True


def _assert_dropped_matches(
    *,
    requested: Mapping[str, object],
    applied: Mapping[str, object],
    dropped: tuple[str, ...],
) -> None:
    """A dropped axis is requested-but-not-applied; anything else contradicts the payloads."""
    for axis in dropped:
        if not _present(requested.get(axis)):
            raise ValueError(f"dropped axis {axis!r} was never requested: {dict(requested)!r}")
        if _present(applied.get(axis)):
            raise ValueError(f"dropped axis {axis!r} is still applied: {dict(applied)!r}")


def _present(value: object) -> bool:
    """Requested value counts as present unless it is ``None``/``False`` (an axis is off)."""
    return value is not None and value is not False


__all__ = [
    "TurnNegotiationCollector",
    "get_turn_negotiation_collector",
    "report_negotiation",
    "reset_process_negotiation_dedupe",
    "turn_llm_negotiation",
]
