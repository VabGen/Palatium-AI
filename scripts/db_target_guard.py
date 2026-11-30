#!/usr/bin/env python
"""Refuse a database-mutating command unless it targets the disposable test database.

Why this exists
---------------
`alembic`, `psql` and ad-hoc scripts read ``Settings`` (``POSTGRES_*``), and an agent
session inherits ``env/.env`` — the working compose database on ``localhost:5434``. A bare
``uv run alembic upgrade head`` therefore reaches a real database even when the task says
"test DB only". The guard is a pre-flight check, not a connection: it reads the env the
next command would read and exits non-zero unless that target is the throwaway cluster.

Two halves, on purpose
----------------------
``host:port`` alone says *where*, not *what*. A tunnel, a second cluster bound to the same
port, or a ``docker run -p 127.0.0.1:55432:5432 postgres`` with the default database would
pass the address check and still be somebody's data. So the target must also carry the
**disposable marker**:

1. ``POSTGRES_DB`` ends with ``_disposable`` (e.g. ``palatium_disposable``) — the cheap
   half, checked without connecting. It is defence in depth, not a security boundary: DNS
   or a port-forward can still lie about the name.
2. the database's own comment is ``palatium-disposable`` (:data:`DISPOSABLE_LABEL`) — the
   half only someone with DDL on that cluster can set. :func:`is_disposable_server_label`
   is the matcher for that deep check; wiring it needs one ``SELECT
   shobj_description(oid, 'pg_database')`` and is deliberately left to the caller, because
   this script must stay connection-free (it runs *before* migrations).

Usage
-----
    uv run python scripts/db_target_guard.py && uv run alembic upgrade head

The policy is fail-closed and has **no bypass flag**: an exception must be granted by the
owner in the task, not enabled by an environment variable an agent can set. Exit codes:
``0`` = disposable target, ``2`` = refused (nothing was connected or written).
"""

from __future__ import annotations

import os
import sys

from collections.abc import Mapping

#: The only target an agent session may write to. A disposable ``pgvector/pgvector:pg18``
#: container bound to loopback on this port:
#: ``docker run -e POSTGRES_DB=palatium_disposable -p 127.0.0.1:55432:5432 ...``.
DISPOSABLE_HOST = "127.0.0.1"
DISPOSABLE_PORT = 55432

#: Database-name marker. A suffix, not a substring: ``palatium_disposable`` passes,
#: ``postgres`` and a production ``palatium`` do not, and nobody names a real database
#: ``..._disposable`` by accident.
DISPOSABLE_DB_SUFFIX = "_disposable"

#: Server-side label (``COMMENT ON DATABASE ... IS 'palatium-disposable'``). Read through
#: ``shobj_description(oid, 'pg_database')``; an agent cannot set it without DDL on the
#: cluster it is trying to protect.
DISPOSABLE_LABEL = "palatium-disposable"

_REFUSAL = (
    "db-target: REFUSED — POSTGRES_HOST/POSTGRES_PORT resolve to {host}:{port}, "
    "not the disposable test database ({wanted_host}:{wanted_port}) with a "
    "POSTGRES_DB ending in {suffix}. "
    "An agent session must not run DDL/DML against the working database. "
    "Start a throwaway cluster and set POSTGRES_HOST/POSTGRES_PORT/POSTGRES_DB explicitly; "
    "a real-database run needs the owner's explicit instruction in this task."
)


class SharedDatabaseTargetError(RuntimeError):
    """The resolved target is not the disposable test database."""

    def __init__(self, *, host: str, port: str, db_name: str = "", reason: str = "host_port") -> None:
        super().__init__(
            _REFUSAL.format(
                host=host or "(unset)",
                port=port or "(unset)",
                wanted_host=DISPOSABLE_HOST,
                wanted_port=DISPOSABLE_PORT,
                suffix=DISPOSABLE_DB_SUFFIX,
            )
        )
        self.host = host
        self.port = port
        self.db_name = db_name
        #: ``host_port`` or ``database_name`` — which half refused. Never a password.
        self.reason = reason


def is_disposable_database_name(name: str) -> bool:
    """True when the database name carries the disposable suffix (case-insensitive)."""
    return name.strip().lower().endswith(DISPOSABLE_DB_SUFFIX)


def is_disposable_server_label(label: str | None) -> bool:
    """True when the server-side database comment is exactly the disposable label.

    Exact match, not a prefix: the label is a claim about the whole cluster, and a
    ``palatium-disposable-test`` next to production would make ``startswith`` dangerous.
    """
    return (label or "").strip().lower() == DISPOSABLE_LABEL


def require_disposable_target(env: Mapping[str, str] | None = None) -> str:
    """Return ``host:port`` when it is the disposable target; raise otherwise.

    Both halves are required: ``POSTGRES_HOST=127.0.0.1`` alone still points at the
    compose database (5434), and a bare ``POSTGRES_PORT=55432`` would resolve the host
    from the env file. No password is read, printed or logged.
    """
    source = os.environ if env is None else env
    host = (source.get("POSTGRES_HOST") or "").strip()
    port = (source.get("POSTGRES_PORT") or "").strip()
    db_name = (source.get("POSTGRES_DB") or "").strip()
    if host != DISPOSABLE_HOST or port != str(DISPOSABLE_PORT):
        raise SharedDatabaseTargetError(host=host, port=port, db_name=db_name)
    if not is_disposable_database_name(db_name):
        raise SharedDatabaseTargetError(host=host, port=port, db_name=db_name, reason="database_name")
    return f"{host}:{port}"


def main(argv: list[str] | None = None) -> int:
    """CLI: print the verified target or refuse. Never opens a connection."""
    _ = argv
    try:
        target = require_disposable_target()
    except SharedDatabaseTargetError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"db-target: {target} (POSTGRES_DB marker {DISPOSABLE_DB_SUFFIX}) is the disposable test database")
    return 0


if __name__ == "__main__":
    sys.exit(main())
