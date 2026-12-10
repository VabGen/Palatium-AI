"""Schemas + tables present in the working database (read-only)."""

from __future__ import annotations

import asyncio

from pathlib import Path

import asyncpg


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
    rows = await conn.fetch(
        "select table_schema, table_name from information_schema.tables "
        "where table_schema not in ('pg_catalog','information_schema') order by 1, 2"
    )
    for row in rows:
        print(row["table_schema"], row["table_name"])
    await conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
