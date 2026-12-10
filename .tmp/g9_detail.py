"""Where the G9 canaries physically live (read-only, minimal excerpts)."""

from __future__ import annotations

import asyncio

from pathlib import Path

import asyncpg

CANARIES = ("ТехноСфера", "Иван Петров", "Анна Смирнова")


def _env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path("env/.env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        values[key] = raw.strip().strip('"').strip("'")
    return values


async def main() -> int:
    env = _env()
    conn = await asyncpg.connect(
        host="localhost",
        port=5434,
        user=env.get("POSTGRES_USER", "postgres"),
        password=env.get("POSTGRES_PASSWORD", ""),
        database=env.get("POSTGRES_DB", "postgres"),
    )
    for canary in CANARIES:
        print(f"=== {canary} ===")
        rows = await conn.fetch(
            "select namespace, entry_key, memory_type, left(value::text, 90) as value_head "
            "from memory.entries where search_text ilike $1 limit 3",
            f"%{canary}%",
        )
        for row in rows:
            print(f"  memory.entries ns={row['namespace']} key={row['entry_key']} type={row['memory_type']}")
            print(f"    value[:90]={row['value_head']!r}")
        rows = await conn.fetch(
            "select role, count(*) c, min(created_at) first_at, max(created_at) last_at "
            "from palatium_ai.dialog_turns where content ilike $1 group by role order by role",
            f"%{canary}%",
        )
        for row in rows:
            print(f"  dialog_turns role={row['role']} count={row['c']} first={row['first_at']} last={row['last_at']}")
        sample = await conn.fetchrow(
            "select role, left(content, 110) head from palatium_ai.dialog_turns "
            "where content ilike $1 order by created_at limit 1",
            f"%{canary}%",
        )
        if sample is not None:
            print(f"  first sample role={sample['role']} content[:110]={sample['head']!r}")
    await conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
