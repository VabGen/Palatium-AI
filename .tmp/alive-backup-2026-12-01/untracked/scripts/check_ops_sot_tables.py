"""Read-only ops check: hybrid-cortex SoT tables on compose Postgres (:5434).

Canon (runbook §6): look at ``memory.entries``, not ``palatium_ai.memory_items``.
Knowledge stays empty until HITL index/ingest. Feedback is under RLS.

Usage:
  uv run python scripts/check_ops_sot_tables.py
  uv run python scripts/check_ops_sot_tables.py --host 127.0.0.1 --port 5434
  docker compose exec -T postgres psql -U postgres -d postgres -c "..."  # see --sql
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ENV = _ROOT / "env" / ".env"

#: Closed list the operator must read. ``memory_items`` is listed only as legacy.
_SOT_COUNTS_SQL = """
SELECT 'memory.entries' AS t, count(*)::bigint AS n FROM memory.entries
UNION ALL SELECT 'memory.extract_jobs', count(*)::bigint FROM memory.extract_jobs
UNION ALL SELECT 'knowledge.documents', count(*)::bigint FROM knowledge.documents
UNION ALL SELECT 'knowledge.chunks', count(*)::bigint FROM knowledge.chunks
UNION ALL SELECT 'palatium_ai.dialog_turns', count(*)::bigint FROM palatium_ai.dialog_turns
UNION ALL SELECT 'palatium_ai.message_feedback', count(*)::bigint FROM palatium_ai.message_feedback
UNION ALL SELECT 'palatium_ai.memory_items', count(*)::bigint FROM palatium_ai.memory_items
ORDER BY 1
"""


def _load_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE loader (quotes stripped). Missing file → empty."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            out[key] = value
    return out


def _connect(*, host: str, port: int, user: str, password: str, dbname: str):  # noqa: ANN202
    import psycopg

    conn = psycopg.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=dbname,
        connect_timeout=10,
    )
    conn.read_only = True
    return conn


def main() -> int:
    """Print SoT table counts; exit 2 when the memory SoT is missing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=_DEFAULT_ENV)
    parser.add_argument("--host", default="")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--user", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--dbname", default="")
    parser.add_argument(
        "--sql",
        action="store_true",
        help="Print the canonical COUNT SQL and exit (for docker compose exec).",
    )
    args = parser.parse_args()
    if args.sql:
        print(_SOT_COUNTS_SQL.strip())
        return 0

    file_env = _load_env_file(args.env_file)
    host = (args.host or os.environ.get("POSTGRES_HOST") or "127.0.0.1").strip()
    # Host clients use the publish port; containers talk on 5432.
    port = int(
        args.port
        or os.environ.get("POSTGRES_PUBLISH_PORT")
        or file_env.get("POSTGRES_PUBLISH_PORT")
        or "5434"
    )
    user = (args.user or os.environ.get("POSTGRES_USER") or file_env.get("POSTGRES_USER") or "postgres").strip()
    password = (
        args.password or os.environ.get("POSTGRES_PASSWORD") or file_env.get("POSTGRES_PASSWORD") or ""
    )
    dbname = (args.dbname or os.environ.get("POSTGRES_DB") or file_env.get("POSTGRES_DB") or "postgres").strip()

    try:
        with _connect(host=host, port=port, user=user, password=password, dbname=dbname) as conn:
            with conn.cursor() as cur:
                cur.execute(_SOT_COUNTS_SQL)
                rows = [(str(name), int(n)) for name, n in cur.fetchall()]
    except Exception as exc:  # noqa: BLE001 — boundary: any driver/network error is ops signal
        print(f"ops-sot: FAILED connect {host}:{port}/{dbname}: {exc}", file=sys.stderr)
        print(
            "Hint: compose publishes Postgres on host :5434 (POSTGRES_PUBLISH_PORT). "
            "Host :5432 is a different instance. Canon SoT = memory.entries, not memory_items.",
            file=sys.stderr,
        )
        return 1

    counts = {name: n for name, n in rows}
    report = {
        "target": f"{host}:{port}/{dbname}",
        "counts": counts,
        "canon": {
            "memory_sot": "memory.entries",
            "legacy_not_sot": "palatium_ai.memory_items",
            "knowledge_empty_until_hitl_index": True,
            "feedback_under_rls": True,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if "memory.entries" not in counts:
        print("ops-sot: REFUSED — memory.entries missing (wrong DB or migrations)", file=sys.stderr)
        return 2
    # Soft warning only: legacy table may still exist with rows; writers must not target it.
    legacy = counts.get("palatium_ai.memory_items", 0)
    if legacy > 0:
        print(
            f"ops-sot: note — palatium_ai.memory_items has {legacy} rows (legacy; not SoT)",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
