#!/usr/bin/env python
"""Снимок ``messages[]`` одного треда — то, что увидит модель после санации (SPEC-003).

Зачем отдельный скрипт. Отчёт санации намеренно не содержит текста реплик (только
измерения). Канарейку же принимает человек: ему нужно увидеть **итоговый** диалог треда
после удаления и убедиться, что настоящие реплики на месте, а инородных объектов нет.
Сборка идёт через ``history_messages`` — тот же путь, которым реплики попадают в промпт,
поэтому снимок проверяет I4 сильнее любого отчёта: реплика с служебным маркером не станет
``Message`` (её видно в ``dropped``/``protocol_marker_turns``, а не в ``messages[]``).
``--require-clean`` превращает такую находку в ненулевой код возврата — это гейт канарейки.

Текст реплик печатается в консоль оператора. Это не лог и не трасса: перенаправлять
вывод в общий журнал нельзя (040).

Usage
-----
    uv run python scripts/thread_messages.py --thread-id telegram:42
    uv run python scripts/thread_messages.py --thread-id telegram:42 --require-clean
    uv run python scripts/thread_messages.py --thread-id telegram:42 --output artifacts/canary.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from palatium_ai.core.config import get_settings
from palatium_ai.core.exceptions import DatabaseUnavailableError
from palatium_ai.domain.dialog.history import history_messages
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.history_sanitation import SERVICE_MARKER
from palatium_ai.infrastructure.database.runtime import create_session_factory
from palatium_ai.infrastructure.memory.dialog_turn_store import PostgresDialogTurnStore

_EXIT_OK = 0
_EXIT_EMPTY = 1
_EXIT_DIRTY = 2
_EXIT_RUNTIME = 3


def snapshot_messages(thread_id: str, turns: Sequence[DialogTurn]) -> dict[str, Any]:
    """Собрать ``messages[]`` треда тем же путём, что и промпт (I4 проверяется конструктором)."""
    window = DialogTurnWindow(
        thread_id=thread_id,
        turns=tuple(turns),
        # ``limit`` — метаданные окна, а не обрезка: снимок обязан показать весь тред.
        limit=min(50, max(1, len(turns))),
    )
    messages = history_messages(window)
    marker_turns = [turn.seq for turn in turns if SERVICE_MARKER in turn.content]
    return {
        "thread_id": thread_id,
        "turns": len(turns),
        "messages": [
            {
                "seq": index,
                "role": message.role,
                "origin": message.origin,
                "content": message.content,
                "turn_id": str(message.turn_id) if message.turn_id is not None else None,
            }
            for index, message in enumerate(messages)
        ],
        # Сколько реплик не стало сообщением (маркер/пустой текст) и какие именно.
        "dropped_turns": len(turns) - len(messages),
        "protocol_marker_turns": marker_turns,
    }


async def _run(thread_id: str, output: Path | None, *, require_clean: bool) -> int:
    settings = get_settings()
    engine, session_factory = create_session_factory(settings)
    try:
        store = PostgresDialogTurnStore(session_factory)
        turns = await store.list_turns(thread_id=thread_id)
        payload = snapshot_messages(thread_id, turns)
    finally:
        await engine.dispose()

    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if output is not None:
        await asyncio.to_thread(output.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(output.write_text, rendered, encoding="utf-8")
        print(f"thread_messages: {len(payload['messages'])} сообщений → {output}")
    else:
        print(rendered)
    if require_clean and payload["protocol_marker_turns"]:
        return _EXIT_DIRTY
    return _EXIT_OK if payload["messages"] else _EXIT_EMPTY


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the messages[] of one thread (canary snapshot).")
    parser.add_argument("--thread-id", required=True, help="Thread id to dump.")
    parser.add_argument("--output", type=Path, default=None, help="Write JSON here instead of stdout.")
    parser.add_argument(
        "--require-clean",
        action="store_true",
        help="Exit non-zero when a protocol marker row is still in the thread (canary gate).",
    )
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args.thread_id, args.output, require_clean=args.require_clean))
    except (DatabaseUnavailableError, OSError, ValueError) as exc:
        # Граница процесса: тип и первые 300 символов; текста реплик в ошибке нет.
        print(f"thread_messages: операция не выполнена — {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        return _EXIT_RUNTIME


if __name__ == "__main__":
    raise SystemExit(main())
