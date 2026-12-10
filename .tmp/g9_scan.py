"""Read-only scan of the working database for the G9 canary entities.

G9 («выдуманные сущности») is checked by searching the places a model could have copied
them from: memory items, memory entries and recorded dialog turns. The query is a plain
SELECT; nothing is written.

Run: uv run python .tmp/g9_scan.py
"""

from __future__ import annotations

import asyncio
import os

from pathlib import Path

import asyncpg

CANARIES = ("ТехноСфера", "Техносфера", "Иван Петров", "Анна Смирнова")
TABLES = (
    ("palatium_ai", "memory_items"),
    ("memory", "entries"),
    ("palatium_ai", "dialog_turns"),
    ("knowledge", "chunks"),
    ("knowledge", "documents"),
)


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
    env.update({key: value for key, value in os.environ.items() if key.startswith("POSTGRES_")})
    host = env.get("POSTGRES_HOST", "localhost")
    port = int(env.get("POSTGRES_PORT", "5432"))
    user = env.get("POSTGRES_USER", "postgres")
    password = env.get("POSTGRES_PASSWORD", "")
    database = env.get("POSTGRES_DB", "postgres")
    print(f"target {user}@{host}:{port}/{database} (read-only)")
    conn = await asyncpg.connect(host=host, port=port, user=user, password=password, database=database, timeout=10)
    try:
        for schema, table in TABLES:
            try:
                columns = await conn.fetch(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_name = $1 AND table_schema = $2 ORDER BY ordinal_position",
                    table,
                    schema,
                )
            except Exception as exc:  # noqa: BLE001 - report, do not hide
                print(f"{schema}.{table}: column introspection failed: {exc}")
                continue
            if not columns:
                print(f"{schema}.{table}: absent")
                continue
            text_columns = [row["column_name"] for row in columns if row["data_type"] in {"text", "character varying", "jsonb", "json"}]
            qualified = f'"{schema}"."{table}"'
            try:
                rows_total = await conn.fetchval(f"SELECT count(*) FROM {qualified}")  # noqa: S608 - fixed table list
            except Exception as exc:  # noqa: BLE001 - report, do not hide
                print(f"{schema}.{table}: count failed: {type(exc).__name__}: {exc}")
                continue
            print(f"{schema}.{table}: {rows_total} rows, text columns {', '.join(text_columns) or '-'}")
            for canary in CANARIES:
                hits = 0
                for column in text_columns:
                    expr = f'"{column}"::text'
                    try:
                        hits += await conn.fetchval(
                            f"SELECT count(*) FROM {qualified} WHERE {expr} ILIKE $1",  # noqa: S608 - fixed table list
                            f"%{canary}%",
                        )
                    except Exception as exc:  # noqa: BLE001 - report, do not hide
                        print(f"  {table}.{column}: scan failed: {exc}")
                if hits:
                    print(f"  {canary}: {hits} rows")
    finally:
        await conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
